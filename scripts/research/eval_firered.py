import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, os, io, json, time, random, statistics
from pathlib import Path
import pyarrow.parquet as pq, soundfile as sf
ROOT=_RESEARCH
sys.path.insert(0,str(ROOT/'repos/FireRedASR2S/fireredasr2s'))
from fireredasr2.asr import FireRedAsr2, FireRedAsr2Config
DATA=_EVAL/'fleurs'
LANGS={'cmn_hans_cn':('Chinese',True,'cer'),'en_us':('English',False,'wer'),'yue_hant_hk':('Cantonese',True,'cer')}
LIMIT=int(sys.argv[1]) if len(sys.argv)>1 else 50
SEED=20261221
tmp=Path('/tmp/fr_eval'); tmp.mkdir(exist_ok=True)
refs={}
jobs=[]
for lang in LANGS:
    rows=pq.read_table(DATA/lang/'validation.parquet',columns=['id','audio','transcription']).to_pylist()
    idxs=sorted(random.Random(SEED).sample(range(len(rows)),min(LIMIT,len(rows))))
    refs[lang]=[]
    for idx in idxs:
        row=rows[idx]; wav,sr=sf.read(io.BytesIO(row['audio']['bytes']),dtype='float32')
        p=tmp/f'{lang}_{idx}.wav'; sf.write(p,wav,sr)
        jobs.append((lang,idx,str(p),row['transcription'])); refs[lang].append(row['transcription'])
t0=time.time(); cfg=FireRedAsr2Config(use_gpu=True,use_half=True,beam_size=3,nbest=1,decode_max_len=300,softmax_smoothing=1.25,aed_length_penalty=0.6,eos_penalty=1.0)
model=FireRedAsr2.from_pretrained('aed',str(ROOT/'weights/FireRedASR2-AED'),cfg)
print('loaded',round(time.time()-t0,1),'s',flush=True)
res={'languages':{}}
BS=8
for lang in LANGS:
    ljobs=[x for x in jobs if x[0]==lang]
    hyps={}; rtfs=[]; n=len(ljobs); t1=time.time()
    for i in range(0,len(ljobs),BS):
        batch=ljobs[i:i+BS]
        outs=model.transcribe([f'{l}_{idx}' for l,idx,_,_ in batch],[p for _,_,p,_ in batch])
        for (l,idx,_,_),o in zip(batch,outs):
            hyps[idx]=o.get('text',''); 
            try: rtfs.append(float(o.get('rtf',0)))
            except: pass
    elapsed=time.time()-t1
    refs_list=[]; hyps_list=[]
    for l,idx,p,r in ljobs:
        refs_list.append(r); hyps_list.append(hyps.get(idx,''))
    res['languages'][lang]={'refs':refs_list,'hyps':hyps_list,'n':n,'elapsed_s':round(elapsed,1),'rtf_mean':round(statistics.mean(rtfs),3) if rtfs else None,'rtf_max':round(max(rtfs),3) if rtfs else None}
    print(lang,'done',n,'elapsed',round(elapsed,1),'rtf',res['languages'][lang]['rtf_mean'],flush=True)
res['load_s']=round(time.time()-t0,1)
json.dump(res,open(ROOT/'outputs/asr_firered.json','w'),ensure_ascii=False,indent=2)
print('ALL DONE',round(time.time()-t0,1),flush=True)
