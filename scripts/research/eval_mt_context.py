import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, json, random, statistics, time
from pathlib import Path
sys.path.insert(0,str(_PROJECT))
sys.path.insert(0,str(_PROJECT/'scripts'))
import httpx, sacrebleu
from eval_glossary import language_aliases, score_terms
from app.languages import LANGUAGES
ROOT=_RESEARCH
DATA=_EVAL/'ifmtbench'/'data'/'test_multi_constraint.jsonl'
LIMIT=15; SEED=20261221
aliases=language_aliases(); items=[]
for line in DATA.read_text().splitlines():
    if not line.strip(): continue
    row=json.loads(line)
    if not any('背景' in c or '上下文' in c for c in row.get('class',[])): continue
    if not row.get('term_dict') or not row.get('generated_background'): continue
    src=aliases.get(str(row.get('origin_language') or '').strip()); tgt=aliases.get(str(row.get('target_language') or '').strip())
    if not src or not tgt or src not in LANGUAGES or tgt not in LANGUAGES or src==tgt: continue
    try: terms=json.loads(row['term_dict']) if isinstance(row['term_dict'],str) else row['term_dict']
    except Exception: continue
    if not isinstance(terms,dict) or not terms: continue
    glossary=[{'source':str(k),'target':(v if isinstance(v,str) else (v[0] if v else ''))} for k,v in terms.items() if (v if isinstance(v,str) else (v[0] if v else ''))]
    if not glossary: continue
    items.append({'source':src,'target':tgt,'text':str(row.get('origin_text') or '').strip(),'reference':str(row.get('output') or '').strip(),'glossary':glossary,'context':str(row.get('generated_background') or '').strip(),'accepted':{g['source']:([g['target']]) for g in glossary}})
rng=random.Random(SEED); items=[items[i] for i in sorted(rng.sample(range(len(items)),min(LIMIT,len(items))))]
print('items',len(items),flush=True)
client=httpx.Client(base_url='http://127.0.0.1:8002',timeout=180)
def call(item, use_context, use_glossary):
    payload={'text':item['text'],'source_lang':item['source'],'target_lang':item['target']}
    if use_context: payload['context']=item['context']
    if use_glossary: payload['glossary']=item['glossary']
    r=client.post('/translate',json=payload); r.raise_for_status(); return r.json()['text']
configs=[('base',False,False),('glossary',False,True),('context',True,False),('context+glossary',True,True)]
out={}
for name,uc,ug in configs:
    refs=[]; hyps=[]; term_m=term_t=0; lat=[]
    for it in items:
        t=time.perf_counter()
        try: h=call(it,uc,ug)
        except Exception as e: h=''; print('ERR',name,repr(e),flush=True)
        lat.append((time.perf_counter()-t)*1000)
        refs.append(it['reference']); hyps.append(h)
        s=score_terms(h,it['accepted']); term_m+=s['matched']; term_t+=s['total']
    chrf=round(sacrebleu.corpus_chrf(hyps,[refs]).score,2)
    out[name]={'chrf':chrf,'term_adherence':round(term_m/term_t,4) if term_t else None,'p50_ms':round(statistics.median(lat),1)}
    print(name,out[name],flush=True)
json.dump({'items':len(items),'configs':out},open(ROOT/'outputs/mt_context_compare.json','w'),ensure_ascii=False,indent=2)
