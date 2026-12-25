import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, json, time, random, unicodedata, statistics
from pathlib import Path
sys.path.insert(0,str(_PROJECT)); sys.path.insert(0,str(_PROJECT/'scripts'))
import types
_stub=types.ModuleType('qwen_asr'); _stub.Qwen3ASRModel=object; sys.modules.setdefault('qwen_asr',_stub)
sys.path.insert(0,str(_RESEARCH/'repos/Index-Translate/inference/llm'))
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from eval_glossary import load_items, language_aliases, score_terms
from translate import trans_prompt, strip_think
ROOT=_RESEARCH
LIMIT=40; SEED=20261221
aliases=language_aliases(); items=load_items(aliases)
if LIMIT and LIMIT<len(items):
    rng=random.Random(SEED); items=[items[i] for i in sorted(rng.sample(range(len(items)),LIMIT))]
print('items',len(items),flush=True)
tok=AutoTokenizer.from_pretrained(str(ROOT/'weights/Index-Translate-2B'),trust_remote_code=True)
model=AutoModelForCausalLM.from_pretrained(str(ROOT/'weights/Index-Translate-2B'),dtype=torch.bfloat16,trust_remote_code=True).to('cuda').eval()
def gen(text, src, tgt, glossary=''):
    prompt=trans_prompt(text, target_lang=tgt, source_lang=src, glossary=glossary)
    msgs=[{'role':'user','content':[{'type':'text','text':prompt}]}]
    inp=tok.apply_chat_template(msgs,tokenize=False,add_generation_prompt=True)
    ids=tok(inp,return_tensors='pt').to('cuda')
    with torch.inference_mode():
        out=model.generate(**ids,max_new_tokens=256,do_sample=False)
    return strip_think(tok.decode(out[0][ids['input_ids'].shape[1]:],skip_special_tokens=True))
# warmup
_=gen('你好，世界。','zh','en'); print('warmup done',flush=True)
total=0; base_m=gl_m=0; base_s=gl_s=0; lat_b=[]; lat_g=[]; examples=[]
for idx,it in enumerate(items,1):
    glossary=', '.join(f"{t['source']}:{t['target']}" for t in it['glossary'])
    tb=time.perf_counter()
    try: base=gen(it['text'],it['source'],it['target'])
    except Exception as e: base=''; print('ERR base',idx,repr(e),flush=True)
    lat_b.append((time.perf_counter()-tb)*1000)
    tg=time.perf_counter()
    try: gl=gen(it['text'],it['source'],it['target'],glossary=glossary)
    except Exception as e: gl=''; print('ERR gl',idx,repr(e),flush=True)
    lat_g.append((time.perf_counter()-tg)*1000)
    bs=score_terms(base,it['accepted']); gs=score_terms(gl,it['accepted'])
    total+=bs['total']; base_m+=bs['matched']; gl_m+=gs['matched']; base_s+=int(bs['matched']==bs['total']); gl_s+=int(gs['matched']==gs['total'])
    if len(examples)<10: examples.append({'source_lang':it['source'],'target_lang':it['target'],'text':it['text'][:300],'terms':it['accepted'],'baseline':{**bs,'text':base[:400]},'glossary':{**gs,'text':gl[:400]}})
    if idx%10==0: print(f'{idx}/{len(items)} base {base_m}/{total} gl {gl_m}/{total}',flush=True)
def pct(v,q):
    v=sorted(v); return round(v[max(0,int(q/100*len(v)+0.999999)-1)],1) if v else None
out={'dataset':'IFMTBench test_single_constraint terminology subset','name':'index-translate-2b','items':len(items),'errors':0,'terms':total,'baseline':{'term_matches':base_m,'term_rate':round(base_m/total,4),'all_terms_sentences':base_s,'all_terms_rate':round(base_s/len(items),4),'latency_ms':{'p50':pct(lat_b,50),'p90':pct(lat_b,90)}},'glossary':{'term_matches':gl_m,'term_rate':round(gl_m/total,4),'all_terms_sentences':gl_s,'all_terms_rate':round(gl_s/len(items),4),'latency_ms':{'p50':pct(lat_g,50),'p90':pct(lat_g,90)}},'examples':examples}
json.dump(out,open(ROOT/'outputs/glossary_index.json','w'),ensure_ascii=False,indent=2)
print(json.dumps({k:out[k] for k in ('items','terms','baseline','glossary')},ensure_ascii=False,indent=2),flush=True)
