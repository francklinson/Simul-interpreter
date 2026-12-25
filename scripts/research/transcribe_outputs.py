import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, json, glob, os, re, unicodedata, time
import numpy as np, torch, soundfile as sf
sys.path.insert(0,str(_PROJECT))
from qwen_asr import Qwen3ASRModel
model_dir=str(_PROJECT/'models'/'Qwen3-ASR-1.7B')
t0=time.time(); m=Qwen3ASRModel.from_pretrained(model_dir, dtype=torch.bfloat16, device_map='cuda:0', max_inference_batch_size=1, max_new_tokens=512); print('loaded',round(time.time()-t0,1),flush=True)
res=json.load(open('outputs/cosyvoice/results.json'))
for r in res['results']:
    wav,sr=sf.read(r['out'],dtype='float32')
    if wav.ndim>1: wav=wav.mean(axis=1)
    t=time.time(); out=m.transcribe(audio=(wav, sr), language=None)[0]
    r['asr_text']=out.text.strip(); r['asr_lang']=getattr(out,'language',None); r['asr_ms']=round((time.time()-t)*1000,1)
    print(r['name'],'->',r['asr_lang'],'|',r['asr_text'],flush=True)
json.dump(res,open('outputs/cosyvoice/results.json','w'),ensure_ascii=False,indent=2)
