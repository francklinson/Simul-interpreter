import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, io, json, random, statistics
from pathlib import Path
import pyarrow.parquet as pq, soundfile as sf, numpy as np
ROOT=_RESEARCH
sys.path.insert(0,str(_PROJECT))
from app.vad import StreamingVad, FRAME_SAMPLES
DATA=_EVAL/'fleurs'
PROFILES={'fast':400,'balanced':550,'accurate':700}
LANGS=['cmn_hans_cn','en_us']
clips=[]
rng=random.Random(20261221)
for lang in LANGS:
    rows=pq.read_table(DATA/lang/'validation.parquet',columns=['audio','transcription']).to_pylist()
    # prefer short clips 2.5-5.2s to test over-segmentation
    cand=[]
    for r in rows[:300]:
        wav,sr=sf.read(io.BytesIO(r['audio']['bytes']),dtype='float32'); dur=len(wav)/sr
        if 2.5<=dur<=5.2: cand.append((lang,wav,r['transcription']))
    for item in rng.sample(cand,min(8,len(cand))): clips.append(item)
print('clips',len(clips),flush=True)
out={}
for name,ms in PROFILES.items():
    v=StreamingVad(min_silence_ms=ms,max_speech_ms=5500,min_speech_ms=300)
    rows=[]
    for lang,wav,ref in clips:
        audio=np.concatenate([wav,np.zeros(16000*2,dtype=np.float32)])
        segs=[]; start_t=None
        events=[]
        for off in range(0,len(audio)-FRAME_SAMPLES+1,FRAME_SAMPLES):
            ev=v.feed(audio[off:off+FRAME_SAMPLES])
            for e in ev:
                if e.kind=='start' and start_t is None: start_t=(off+FRAME_SAMPLES)/16000
                elif e.kind=='segment': segs.append({'end':round((off+FRAME_SAMPLES)/16000,3),'dur':round(e.duration_s,2)})
        v.reset()
        clip_dur=len(wav)/16000
        rows.append({'lang':lang,'clip_dur':round(clip_dur,2),'segments':len(segs),'seg_durs':[s['dur'] for s in segs],'end_after_clip':round(segs[0]['end']-clip_dur,3) if segs else None})
    over=sum(1 for r in rows if r['segments']>1)
    lat=[r['end_after_clip'] for r in rows if r['end_after_clip'] is not None]
    out[name]={'min_silence_ms':ms,'clips':len(rows),'over_segmented':over,'endpoint_after_clip_ms':round(statistics.mean(lat)*1000,1) if lat else None,'rows':rows}
    print(name,'over',over,'endpoint_after_clip_ms',out[name]['endpoint_after_clip_ms'],flush=True)
json.dump(out,open(ROOT/'outputs/vad_profiles.json','w'),ensure_ascii=False,indent=2)
