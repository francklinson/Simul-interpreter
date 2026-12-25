import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
"""Offline replay of a streaming cascade: Confucius4-R2T2 (LSP) -> Hy-MT2 -> Qwen3-TTS.
Measures partial text, incremental commit, first MT, first audio, and final quality.
"""
import base64, json, os, select, subprocess, sys, time, unicodedata
from pathlib import Path
import httpx, numpy as np, soundfile as sf

ROOT=_RESEARCH
WAV=Path(sys.argv[1] if len(sys.argv)>1 else '/tmp/stream_zh.wav')
REF_PATH=Path(sys.argv[2] if len(sys.argv)>2 else '/tmp/stream_zh.txt')
REF=REF_PATH.read_text().strip() if REF_PATH.exists() else ''
ASR_URL='http://127.0.0.1:8094/v1/audio/transcriptions/live?model=confucius-r2t2&sample_rate=16000&channels=1&sample_format=s16le'
MT_URL='http://127.0.0.1:8002/translate'
TTS_URL='http://127.0.0.1:8093/v1/audio/speech'
OUT=ROOT/'outputs/streaming'; OUT.mkdir(parents=True, exist_ok=True)
PUNCT='。！？，；：.!?,;:'
STABLE_S=0.55
stability_commit=True
if '--no-stability' in sys.argv: stability_commit=False

wav,sr=sf.read(WAV,dtype='float32'); DUR=len(wav)/sr
mt=httpx.Client(timeout=60.0); tts=httpx.Client(base_url='http://127.0.0.1:8093',timeout=60.0)
events=[]; commits=[]; audio_chunks=[]; cumulative=''; committed=''; last_new=time.perf_counter()
t0=None; t_first_partial=None; t_first_commit=None; t_first_audio=None; t_final=None; final_text=''
def log(kind, **kw):
    e={'t': round(time.perf_counter()-t0,3) if t0 else None,'kind':kind,**kw}; events.append(e); print(json.dumps(e,ensure_ascii=False),flush=True)
def translate(seg, context=''):
    payload={'text':seg,'source_lang':'zh','target_lang':'en'}
    if context: payload['context']=context
    t=time.perf_counter(); r=mt.post(MT_URL,json=payload); r.raise_for_status(); j=r.json()
    log('mt',text=seg,translation=j['text'],ms=round((time.perf_counter()-t)*1000,1)); return j['text']
def speak(text):
    payload={'model':'qwen3-tts-stream','input':text,'voice':'Ryan','language':'English','stream':True,'stream_format':'sse','response_format':'pcm'}
    t=time.perf_counter(); first=None; first_abs=None; pcm=bytearray()
    with tts.stream('POST','/v1/audio/speech',json=payload,headers={'Accept':'text/event-stream'}) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith('data:'): continue
            raw=line[5:].strip()
            if not raw or raw=='[DONE]': continue
            ev=json.loads(raw)
            if ev.get('type')=='speech.audio.delta' and ev.get('audio'):
                if first is None:
                    first=time.perf_counter()-t; first_abs=time.perf_counter()
                pcm.extend(base64.b64decode(ev['audio']))
    log('tts',text=text,first_ms=round(first*1000,1) if first else None,total_ms=round((time.perf_counter()-t)*1000,1))
    return bytes(pcm),first,first_abs
def commit(seg, reason):
    global t_first_commit, t_first_audio
    seg=seg.strip()
    if not seg: return
    now=time.perf_counter()-t0
    if t_first_commit is None: t_first_commit=now
    log('commit',text=seg,reason=reason,t=round(now,3))
    tr=translate(seg)
    pcm,first,first_abs=speak(tr)
    if pcm:
        audio_chunks.append(pcm)
        if t_first_audio is None and first_abs is not None:
            t_first_audio=first_abs-t0
            log('first_audio',t=round(t_first_audio,3),first_tts_ms=round(first*1000,1) if first else None)
    commits.append({'text':seg,'translation':tr,'reason':reason,'t_commit':round(now,3),'audio_bytes':len(pcm)})
# launch ffmpeg real-time into curl live ingest
p_ff=subprocess.Popen(['ffmpeg','-loglevel','error','-re','-i',str(WAV),'-ar','16000','-ac','1','-f','s16le','-'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
p_curl=subprocess.Popen(['curl','-sS','-N','-X','POST','-H','Expect:','-T','-',ASR_URL],stdin=p_ff.stdout,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,bufsize=1)
if p_ff.stdout: p_ff.stdout.close()
t0=time.perf_counter(); log('start',audio_dur=round(DUR,2),baseline_vad_ms=550)
def uncommitted():
    return cumulative[len(committed):]
def try_commit(final=False):
    global committed
    rem=uncommitted()
    if not rem: return
    cut=-1
    for i,ch in enumerate(rem):
        if ch in PUNCT: cut=i+1
    if cut>0:
        seg=rem[:cut]; committed=cumulative[:len(committed)+cut]
        commit(seg, 'final' if final and len(committed)==len(cumulative) else 'punct')
    elif final:
        committed=cumulative; commit(rem,'final')
while True:
    ready,_,_=select.select([p_curl.stdout],[],[],0.05)
    if ready:
        line=p_curl.stdout.readline()
        if not line: break
        line=line.strip()
        if not line.startswith('data:'): continue
        raw=line[5:].strip()
        if not raw or raw=='[DONE]': continue
        ev=json.loads(raw)
        typ=ev.get('type')
        if typ in ('transcript.text.partial','transcript.text.delta'):
            delta=ev.get('delta')
            if delta is None: delta=ev.get('text','')
            if delta:
                cumulative+=delta; last_new=time.perf_counter()
                if t_first_partial is None:
                    t_first_partial=time.perf_counter()-t0; log('first_partial',text=cumulative,t=round(t_first_partial,3))
                try_commit(False)
        elif typ=='transcript.text.done':
            t_final=time.perf_counter()-t0; final_text=ev.get('text') or cumulative
            # Final text is authoritative; sync before committing any tail.
            if final_text and len(final_text)>=len(cumulative): cumulative=final_text
            log('asr_done',text=final_text,t=round(t_final,3)); break
        elif typ=='error':
            log('asr_error',error=ev)
    else:
        if stability_commit and uncommitted() and (time.perf_counter()-last_new)>=STABLE_S:
            rem=uncommitted()
            # stability commit only if enough content, avoid single-char fragments
            if len(rem)>=4:
                committed=cumulative; commit(rem,'stable')
# ensure remaining committed after final
if cumulative and uncommitted(): try_commit(True)
try: p_curl.wait(timeout=10)
except Exception: p_curl.kill()
try: p_ff.wait(timeout=10)
except Exception: p_ff.kill()
# save combined audio
if audio_chunks:
    pcm=b''.join(audio_chunks); arr=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768.0
    sf.write(OUT/'streaming_first_audio.wav',arr,24000)
summary={
 'input_wav':str(WAV),'audio_dur_s':round(DUR,2),'reference':REF,'final_asr':final_text,
 't_first_partial':round(t_first_partial,3) if t_first_partial else None,
 't_first_commit':round(t_first_commit,3) if t_first_commit else None,
 't_first_audio':round(t_first_audio,3) if t_first_audio else None,
 't_final_asr':round(t_final,3) if t_final else None,
 'first_audio_before_speech_end_s': round(DUR-t_first_audio,3) if t_first_audio else None,
 'commits':commits,'events':events,
}
(OUT/'streaming_result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k not in ('events','commits')},ensure_ascii=False),flush=True)
