"""UNIO API: local PostgreSQL logging, retrieval and model routing."""
from contextlib import asynccontextmanager
import hashlib, json, os, time, uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pypdf import PdfReader

from app.db import create_pool
from app.auth import router as auth_router, require_user
from app.gateway import answer as model_answer, verify as model_verify, available_providers, provider_status
from app.router import inspect_prompt, calculate, choose_model, model_candidates, score_models
from app.types import QueryRequest, QueryResponse

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
_embedder = None


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Create real local vectors for uploaded PDF chunks; never store dummy vectors."""
    global _embedder
    from fastembed import TextEmbedding
    if _embedder is None:
        _embedder = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
    return [vector.tolist() for vector in _embedder.embed(texts)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db = await create_pool()
    async with app.state.db.acquire() as conn:
        await conn.execute("""create table if not exists users (
          id bigint generated always as identity primary key, first_name text not null,
          last_name text not null, email text not null unique, password_salt bytea not null,
          password_hash bytea not null, created_at timestamptz not null default now());
          create table if not exists auth_sessions (
          token_hash bytea primary key, user_id bigint not null references users(id) on delete cascade,
          expires_at timestamptz not null, created_at timestamptz not null default now());
          create index if not exists ix_auth_sessions_user on auth_sessions(user_id);""")
        await conn.execute("alter table requests add column if not exists user_id bigint references users(id) on delete set null")
    yield
    await app.state.db.close()


app = FastAPI(title="UNIO", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(auth_router)


@app.get("/health")
async def health():
    try:
        async with app.state.db.acquire() as conn:
            await conn.fetchval("select 1")
        return {"status":"ok","database":"connected"}
    except Exception as exc:
        raise HTTPException(503, detail="Database unavailable") from exc


@app.get("/api/routing/options")
async def routing_options():
    candidates=model_candidates(include_disabled=True)
    return {
        "providers": provider_status(),
        "providers_with_keys": sorted(available_providers()),
        "quota_verified": False,
        "models": [{"provider": c["provider"], "model": c["model"], "variant": c["variant"], "task_fit_prior": c["fit"], "eligible": c["eligible"]} for c in candidates if c["eligible"]],
        "hypothetical_models": [{"provider": c["provider"], "model": c["model"], "variant": c["variant"], "task_fit_prior": c["fit"], "eligible": False} for c in candidates if not c["eligible"]],
        "note": "A configured key does not confirm model access or remaining free quota. Kimi stays disabled until KIMI_FREE_QUOTA_CONFIRMED=true because its API Platform is pay-as-you-go. Route scores are heuristics; latency estimates improve as calls are recorded.",
    }


async def write_node(conn, rid, node, kind, status="ok", tier=None, output=None, latency=0, error=None):
    await conn.execute("""insert into node_runs(request_id,node_id,node_type,tier,depends_on,status,output_text,latency_ms,error)
      values($1,$2,$3,$4,'[]'::jsonb,$5,$6,$7,$8) on conflict(request_id,node_id) do update set status=excluded.status,output_text=excluded.output_text,latency_ms=excluded.latency_ms,error=excluded.error""",
      rid,node,kind,tier,status,output,latency,error)


async def log_call(conn, rid, role, provider, model, result, elapsed, status="ok", error=None):
    inp,out=result if result else (0,0)
    await conn.execute("insert into model_calls(request_id,role,provider,model_id,input_tokens,output_tokens,latency_ms,cost_usd,status,error) values($1,$2,$3,$4,$5,$6,$7,0,$8,$9)",rid,role,provider,model,inp,out,elapsed,status,error)


async def search_docs(conn, prompt):
    # Combine PostgreSQL full-text matching with cosine similarity from the
    # locally generated BGE embedding. OR keyword terms avoid requiring every
    # word in a natural-language question to occur in the same chunk.
    terms=" | ".join(__import__('re').findall(r"[\w]+",prompt))
    if not terms: return []
    query_vector=embed_texts([prompt])[0]
    return await conn.fetch("""select c.content,c.page,d.name,ts_rank_cd(c.tsv,q) rank,
      1-(c.embedding OPERATOR(extensions.<=>) $2) similarity
      from chunks c join documents d on d.id=c.document_id,
      websearch_to_tsquery('english',$1) q
      where c.tsv @@ q or c.embedding OPERATOR(extensions.<=>) $2 < 0.55
      order by (ts_rank_cd(c.tsv,q) + coalesce(1-(c.embedding OPERATOR(extensions.<=>) $2),0)) desc limit 4""",terms,query_vector)


@app.post("/api/query", response_model=QueryResponse)
async def query(body: QueryRequest, user=Depends(require_user)):
    rid=uuid.uuid4(); prompt=body.prompt.strip(); f=inspect_prompt(prompt); start=time.perf_counter()
    if not prompt: raise HTTPException(422,"Prompt cannot be empty")
    trace=[]; sources=[]; escalations=0; confidence=.0; performance={}
    try:
        async with app.state.db.acquire() as conn:
            await conn.execute("insert into requests(id,query_text,query_hash,features,complexity,risk,final_decision,user_id) values($1,$2,$3,$4::jsonb,$5,$6,'error',$7)",
              rid,prompt,hashlib.sha256(prompt.encode()).hexdigest(),json.dumps({"retrieval":f.retrieval,"arithmetic":f.arithmetic,"task":f.task,"expected_output_tokens":f.expected_output_tokens}),f.complexity,f.risk,user["id"])
            await write_node(conn,rid,"analysis","analysis",output="Prompt features and risk checked")
            trace.append({"node":"analysis","status":"ok","task":f.task,"complexity":round(f.complexity,2),"risk":f.risk,"retrieval":f.retrieval,"expected_output_tokens":f.expected_output_tokens})
            contexts=await search_docs(conn,prompt) if f.retrieval else []
            if f.retrieval:
                sources=[{"document":r['name'],"page":r['page'],"snippet":r['content'][:360]} for r in contexts]
                f.estimated_input_tokens += sum(max(1,len(s["snippet"])//4) for s in sources)
                await write_node(conn,rid,"retrieve","retrieve",output=json.dumps(sources))
                trace.append({"node":"retrieve","status":"ok","matches":len(sources)})
            history=await conn.fetch("select provider,model_id,avg(latency_ms) avg_latency_ms,avg(input_tokens) avg_input_tokens,avg(output_tokens) avg_output_tokens from model_calls where status='ok' group by provider,model_id")
            performance={f"{r['provider']}:{r['model_id']}":dict(r) for r in history}
        if f.arithmetic:
            answer_text=str(calculate(f.expression)); model="calculator"; provider="local"; confidence=1.; decision="accept"
            trace.append({"node":"calculator","status":"ok"})
            async with app.state.db.acquire() as conn: await write_node(conn,rid,"calculator","tool",output=answer_text)
        else:
            eligible_alternatives=score_models(f,performance)
            alternatives=score_models(f,performance,include_disabled=True)
            route=eligible_alternatives[0]
            model=route["model"]; provider=route["provider"]
            provider_states=provider_status()
            unavailable=[{"provider":name,"reason":state["reason"]} for name,state in provider_states.items() if state["key_configured"] and not state["enabled"]]
            trace.append({"node":"route","status":"ok","task":f.task,"model":model,"provider":provider,"score":route["score"],"reason":route["reason"],"latency_basis":route["latency_basis"],"alternatives":alternatives,"eligible_alternatives":eligible_alternatives,"unavailable_providers":unavailable,"comparison_note":"Route score and model confidence are uncalibrated heuristics, not percentages of expected answer correctness. Disabled models are hypothetical only and are not called."})
            evidence="\n\nProject sources:\n"+"\n".join(f"[{s['document']} p.{s['page']}] {s['snippet']}" for s in sources) if sources else ""
            generation_route=route
            generated=time.perf_counter()
            try:
                answer_text,ti,to=await model_answer(prompt+evidence,model,provider,f.expected_output_tokens)
                latency=int((time.perf_counter()-generated)*1000)
                async with app.state.db.acquire() as conn:
                    await log_call(conn,rid,"generator",provider,model,(ti,to),latency)
                    await write_node(conn,rid,"generate","generate",tier=route["variant"],output=answer_text,latency=latency)
            except Exception as exc:
                latency=int((time.perf_counter()-generated)*1000)
                async with app.state.db.acquire() as conn:
                    await log_call(conn,rid,"generator",provider,model,None,latency,"error",type(exc).__name__)
                    await write_node(conn,rid,"generate","generate",status="error",tier=route["variant"],error=type(exc).__name__)
                other_provider=any(c["provider"] != provider for c in model_candidates())
                fallback_route=choose_model(f,performance,exclude={provider}) if other_provider else choose_model(f,performance,exclude_models={model})
                trace.append({"node":"fallback","status":"attempted","model":fallback_route["model"],"provider":fallback_route["provider"],"reason":"Primary model call failed; trying the best remaining configured model."})
                generated=time.perf_counter(); model=fallback_route["model"]; provider=fallback_route["provider"]
                answer_text,ti,to=await model_answer(prompt+evidence,model,provider,f.expected_output_tokens)
                latency=int((time.perf_counter()-generated)*1000)
                async with app.state.db.acquire() as conn:
                    await log_call(conn,rid,"generator",provider,model,(ti,to),latency)
                    await write_node(conn,rid,"generate_fallback","generate",tier=fallback_route["variant"],output=answer_text,latency=latency)
                generation_route=fallback_route
            trace.append({"node":"generate","tier":generation_route["variant"],"model":model,"provider":provider,"status":"ok","latency_ms":latency})
            confidence=.62+generation_route["fit"]*.18
            if sources: confidence=min(.88,confidence+.04)
            verdict="unsure"
            if f.risk=="high" or f.complexity>=.65 or sources:
                verify_start=time.perf_counter()
                try:
                    verifier_route=choose_model(f,performance,exclude={provider})
                    verdict_raw,vi,vo=await model_verify(prompt+evidence,answer_text,verifier_route["model"],verifier_route["provider"])
                    parsed=json.loads(verdict_raw); verdict=parsed.get("verdict","unsure").lower()
                    if verdict not in {"pass","fail","unsure"}: verdict="unsure"
                    verify_latency=int((time.perf_counter()-verify_start)*1000)
                    async with app.state.db.acquire() as conn:
                        await log_call(conn,rid,"verifier",verifier_route["provider"],verifier_route["model"],(vi,vo),verify_latency)
                        await write_node(conn,rid,"verify","verify",tier="verifier",output=verdict_raw,latency=verify_latency)
                    confidence={"pass":min(.98,confidence+.12),"unsure":confidence,"fail":min(.3,confidence)}[verdict]
                    trace.append({"node":"verify","status":"ok","verdict":verdict,"model":verifier_route["model"],"provider":verifier_route["provider"],"latency_ms":verify_latency})
                except Exception as exc:
                    async with app.state.db.acquire() as conn:
                        await log_call(conn,rid,"verifier",verifier_route["provider"] if 'verifier_route' in locals() else provider,verifier_route["model"] if 'verifier_route' in locals() else model,None,int((time.perf_counter()-verify_start)*1000),"error",type(exc).__name__)
                    trace.append({"node":"verify","status":"error","error":type(exc).__name__})
            threshold=.85 if f.risk=="high" else .70
            if verdict=="fail":
                try:
                    escalation_route=choose_model(f,performance,exclude={provider})
                    escalations=1; esc_start=time.perf_counter()
                    answer_text,ti,to=await model_answer(prompt+evidence,escalation_route["model"],escalation_route["provider"],f.expected_output_tokens)
                    model=escalation_route["model"]; provider=escalation_route["provider"]
                    esc_latency=int((time.perf_counter()-esc_start)*1000)
                    async with app.state.db.acquire() as conn:
                        await log_call(conn,rid,"escalation",provider,model,(ti,to),esc_latency)
                        await write_node(conn,rid,"escalate","generate",tier=escalation_route["variant"],output=answer_text,latency=esc_latency)
                    trace.append({"node":"escalate","tier":escalation_route["variant"],"model":model,"provider":provider,"status":"ok","latency_ms":esc_latency})
                    confidence=.68
                except Exception as exc:
                    trace.append({"node":"escalate","status":"error","error":type(exc).__name__})
            decision="accept" if confidence>=threshold and (f.risk!="high" or verdict=="pass") else "abstain"
            if decision=="abstain": answer_text+="\n\nUNIO could not verify this answer to the required confidence. Check an authoritative source."
        route_entry=next((item for item in trace if item.get("node")=="route"),None)
        if route_entry:
            route_entry["executed_model"]=model
            route_entry["executed_provider"]=provider
            for alternative in route_entry["alternatives"]:
                alternative["selected"]=(alternative["model"]==model and alternative["provider"]==provider)
                if not alternative["eligible"]:
                    alternative["blocked_reason"]=next((entry["reason"] for entry in route_entry["unavailable_providers"] if entry["provider"]==alternative["provider"]),"Provider is disabled.")
        elapsed=int((time.perf_counter()-start)*1000)
        async with app.state.db.acquire() as conn:
            await conn.execute("update requests set final_answer=$2,final_decision=$3,confidence=$4,total_latency_ms=$5,graph=$6::jsonb,escalations=$7 where id=$1",rid,answer_text,decision,confidence,elapsed,json.dumps(trace),escalations)
            sig={"risk":f.risk,"complexity":f.complexity,"retrieval":bool(sources)}
            await conn.execute("insert into decisions(request_id,step,tier,signals,confidence,threshold,action,reason) values($1,1,$2,$3::jsonb,$4,$5,$6,$7)",rid,model if not f.arithmetic else "tool",json.dumps(sig),confidence,1.0 if f.arithmetic else (.85 if f.risk=="high" else .70),decision,"parsed task, route score, and confidence policy")
        return QueryResponse(request_id=str(rid),answer=answer_text,model=model,provider=provider,confidence=confidence,decision=decision,sources=sources,trace=trace)
    except HTTPException: raise
    except Exception as exc:
        async with app.state.db.acquire() as conn:
            await conn.execute("update requests set final_decision='error',total_latency_ms=$2 where id=$1",rid,int((time.perf_counter()-start)*1000))
        raise HTTPException(502,detail=f"Request failed: {type(exc).__name__}") from exc


@app.post("/api/documents")
async def upload_document(file: UploadFile=File(...), user=Depends(require_user)):
    if not file.filename or not file.filename.lower().endswith('.pdf'):
        raise HTTPException(415,"Upload a PDF document")
    raw=await file.read()
    if len(raw)>15*1024*1024: raise HTTPException(413,"PDF must be 15 MB or smaller")
    digest=hashlib.sha256(raw).hexdigest()
    try:
        reader=PdfReader(__import__('io').BytesIO(raw)); pages=[(i+1,(p.extract_text() or "")) for i,p in enumerate(reader.pages)]
    except Exception as exc: raise HTTPException(400,"Could not read PDF") from exc
    chunks=[]
    for page,text in pages:
        pos=0
        while pos<len(text):
            chunks.append((page,text[pos:pos+900])); pos+=750
    vectors = embed_texts([content for _, content in chunks]) if chunks else []
    async with app.state.db.acquire() as conn:
        async with conn.transaction():
            did=await conn.fetchval("insert into documents(name,sha256) values($1,$2) on conflict(sha256) do update set name=excluded.name returning id",Path(file.filename).name,digest)
            await conn.execute("delete from chunks where document_id=$1", did)
            for (page,content),vector in zip(chunks,vectors):
                await conn.execute("insert into chunks(document_id,page,content,embedding) values($1,$2,$3,$4)",did,page,content,vector)
    return {"document_id":did,"name":Path(file.filename).name,"pages":len(pages),"chunks":len(chunks),"indexed":bool(chunks)}


@app.get("/api/admin/summary")
async def admin_summary(user=Depends(require_user)):
    async with app.state.db.acquire() as conn:
        summary=await conn.fetchrow("select count(*) requests,avg(confidence) confidence,avg((escalations>0)::int) escalation_rate,avg((final_decision='abstain')::int) abstain_rate,avg(total_latency_ms) avg_latency_ms from requests where final_decision is not null and user_id=$1",user["id"])
        usage=await conn.fetch("select c.provider,c.role,c.model_id,count(*) calls,coalesce(sum(c.input_tokens+c.output_tokens),0) tokens,avg(c.latency_ms) avg_latency_ms from model_calls c join requests r on r.id=c.request_id where c.status='ok' and r.user_id=$1 group by c.provider,c.role,c.model_id order by calls desc",user["id"])
        decisions=await conn.fetch("select final_decision action,count(*) calls from requests where final_decision is not null and user_id=$1 group by final_decision",user["id"])
    return {"summary":dict(summary),"models":[dict(r) for r in usage],"decisions":[dict(r) for r in decisions]}


@app.get("/api/requests/{request_id}")
async def request_trace(request_id: uuid.UUID, user=Depends(require_user)):
    async with app.state.db.acquire() as conn:
        req=await conn.fetchrow("select id,query_text,final_answer,final_decision,confidence,escalations,total_latency_ms from requests where id=$1 and user_id=$2",request_id,user["id"])
        if not req: raise HTTPException(404,"Request not found")
        nodes=await conn.fetch("select node_id,node_type,tier,status,latency_ms,error from node_runs where request_id=$1 order by id",request_id)
        decisions=await conn.fetch("select step,tier,confidence,threshold,action,reason,signals from decisions where request_id=$1 order by step",request_id)
    return {"request":dict(req),"nodes":[dict(x) for x in nodes],"decisions":[dict(x) for x in decisions]}
