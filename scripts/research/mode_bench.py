import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import argparse, asyncio, base64, json, time, wave
from pathlib import Path
import librosa, numpy as np, websockets

async def run(args):
    audio,sr=librosa.load(args.audio,sr=16000,mono=True)
    pcm=(np.clip(audio,-1,1)*32767).astype(np.int16)
    outdir=Path(args.out_dir); outdir.mkdir(parents=True,exist_ok=True)
    name=f'{args.mode}_{Path(args.audio).stem}_{args.target}'
    events=[]; pcm_bytes=bytearray(); st={'first_audio':None,'t_last_sent':None,'ready':None,'t0':None,'done':None}
    ready_evt=asyncio.Event(); done_evt=asyncio.Event(); err=None
    async def reader(ws):
        nonlocal err
        async for raw in ws:
            if isinstance(raw,bytes): continue
            m=json.loads(raw); now=time.perf_counter(); typ=m.get('type')
            t=(now-st['t0']) if st['t0'] else None
            events.append({'t':round(t,3) if t is not None else None,'type':typ,**{k:m.get(k) for k in ('text','message','id','language') if m.get(k) is not None}})
            if typ=='ready':
                st['ready']=now; ready_evt.set()
            elif typ in ('audio','pcm'):
                data=m.get('data')
                if data:
                    try: b=base64.b64decode(data)
                    except Exception: b=b''
                    if b:
                        if st['first_audio'] is None: st['first_audio']=now
                        pcm_bytes.extend(b)
            elif typ=='error':
                err=m.get('message') or str(m); print('ERROR',m,flush=True)
            elif typ=='done':
                st['done']=now; done_evt.set()
    async with websockets.connect(args.url,max_size=64*1024*1024) as ws:
        conn=time.perf_counter()
        task=asyncio.create_task(reader(ws))
        msg={'type':'start','mode':args.mode,'source_lang':args.source,'target_lang':args.target,'tts':True}
        if args.speaker: msg['speaker']=args.speaker
        await ws.send(json.dumps(msg))
        await asyncio.wait_for(ready_evt.wait(),timeout=120)
        ready_s=st['ready']-conn
        t0=time.perf_counter(); st['t0']=t0
        for off in range(0,len(pcm),512):
            await ws.send(pcm[off:off+512].tobytes())
            st['t_last_sent']=time.perf_counter()
            await asyncio.sleep(0.032)
        last_sent_rel=st['t_last_sent']-t0
        await ws.send(json.dumps({'type':'stop'}))
        try: await asyncio.wait_for(done_evt.wait(),timeout=180)
        except asyncio.TimeoutError: pass
        task.cancel()
        try: await task
        except BaseException: pass
    audio_dur=len(audio)/16000
    fa=(st['first_audio']-t0) if st['first_audio'] else None
    summary={'mode':args.mode,'audio':args.audio,'source':args.source,'target':args.target,'audio_dur_s':round(audio_dur,2),
             'ready_s':round(ready_s,3),'first_audio_s':round(fa,3) if fa is not None else None,
             'first_audio_after_last_sent_s':round(fa-last_sent_rel,3) if fa is not None else None,
             'first_translation_s':next((e['t'] for e in events if e['type']=='translation'),None),
             'first_audio_before_end_s':round(audio_dur-fa,3) if fa is not None else None,
             'pcm_bytes':len(pcm_bytes),'error':err,'events':events}
    if pcm_bytes:
        wav=outdir/f'{name}.wav'; arr=np.frombuffer(bytes(pcm_bytes),dtype='<i2')
        with wave.open(str(wav),'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(arr.tobytes())
        summary['wav']=str(wav)
    (outdir/f'{name}.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k not in ('events',)},ensure_ascii=False),flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('audio'); ap.add_argument('--mode',default='cascade',choices=['cascade','e2e','simul'])
    ap.add_argument('--source',default='zh'); ap.add_argument('--target',default='en'); ap.add_argument('--speaker',default=None)
    ap.add_argument('--url',default='ws://127.0.0.1:8765/ws/stream'); ap.add_argument('--out-dir',default=str(_RESEARCH/'outputs'/'mode_compare'))
    asyncio.run(run(ap.parse_args()))
