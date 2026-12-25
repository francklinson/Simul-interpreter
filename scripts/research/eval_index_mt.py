import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, json, time, random, statistics, re
from pathlib import Path
import pyarrow.parquet as pq
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
ROOT=_RESEARCH
DATA=_EVAL/'flores200'
LANG_NAMES={'en':'英语','zh':'中文','ja':'日语','fr':'法语'}
def load_flores():
    files={'en-zh':('en','zh'),'en-ja':('en','ja'),'en-fr':('en','fr')}
    rows_by_pair={}
    for pair,(a,b) in files.items():
        table=pq.read_table(DATA/pair/'test.parquet', columns=[pair])
        rows_by_pair[pair]=[row[pair] for row in table.to_pylist()]
    base=rows_by_pair['en-zh']; rows=[]
    for i in range(len(base)):
        rows.append({'en':base[i]['en'],'zh':base[i]['zh'],'ja':rows_by_pair['en-ja'][i]['ja'],'fr':rows_by_pair['en-fr'][i]['fr']})
    return rows
def strip_think(text):
    if '</think>' in text: text=text.split('</think>',1)[1]
    return text.strip().removeprefix('<think>').strip()
def pct(v,q):
    v=sorted(v); return round(v[max(0,int((q/100)*len(v)+0.999999)-1)],1) if v else None
DIRECTIONS=['en>zh','zh>en','en>ja','ja>en','en>fr','fr>en','zh>fr','fr>zh','zh>ja','ja>zh','fr>ja','ja>fr']
LIMIT=int(sys.argv[1]) if len(sys.argv)>1 else 50
SEED=20261221
rows=load_flores(); indices=sorted(random.Random(SEED).sample(range(len(rows)),min(LIMIT,len(rows))))
t0=time.time(); tok=AutoTokenizer.from_pretrained(str(ROOT/'weights/Index-Translate-2B'), trust_remote_code=True)
model=AutoModelForCausalLM.from_pretrained(str(ROOT/'weights/Index-Translate-2B'), dtype=torch.bfloat16, trust_remote_code=True).to('cuda').eval()
print('loaded',round(time.time()-t0,1),'s vram',round(torch.cuda.memory_allocated()/1e9,2),flush=True)
def translate(text, tgt):
    prompt=f"请将以下文本翻译为{LANG_NAMES[tgt]}，直接输出翻译结果，不要进行任何解释。\n\n{text.strip()}"
    msgs=[{'role':'user','content':[{'type':'text','text':prompt}]}]
    inp=tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    ids=tok(inp, return_tensors='pt').to('cuda')
    with torch.inference_mode():
        out=model.generate(**ids, max_new_tokens=256, do_sample=False)
    return strip_think(tok.decode(out[0][ids['input_ids'].shape[1]:], skip_special_tokens=True))
res={'dataset':'FLORES-200 test (CC-BY-SA-4.0)','name':'index-translate-2b','limit_per_direction':len(indices),'seed':SEED,'directions':{}}
# warmup
_=translate('你好，世界。','en'); print('warmup done',flush=True)
for d in DIRECTIONS:
    src,tgt=d.split('>'); lat=[]; refs=[]; hyps=[]; samples=[]; errors=0
    for idx in indices:
        s=rows[idx][src].replace('\xa0',' ').strip(); r=rows[idx][tgt].replace('\xa0',' ').strip()
        if not s or not r: continue
        st=time.perf_counter()
        try:
            h=translate(s,tgt)
        except Exception as e:
            errors+=1; h=''; print('ERR',d,idx,repr(e),flush=True)
        lat.append((time.perf_counter()-st)*1000); refs.append(r); hyps.append(h); samples.append({'source':s,'reference':r,'hypothesis':h})
    res['directions'][d]={'source':src,'target':tgt,'count':len(refs),'errors':errors,'p50_ms':pct(lat,50),'p90_ms':pct(lat,90),'examples':samples}
    res['directions'][d]['_refs']=refs; res['directions'][d]['_hyps']=hyps
    print(f'[{d}] count={len(refs)} errors={errors} p50={pct(lat,50)}ms',flush=True)
json.dump(res,open(ROOT/'outputs/mt_index_raw.json','w'),ensure_ascii=False,indent=2)
print('ALL DONE',round(time.time()-t0,1),'s',flush=True)
