import os
from pathlib import Path
_PROJECT = Path(os.environ.get("SIMUL_PROJECT_ROOT", str(Path(__file__).resolve().parents[2])))
_RESEARCH = Path(os.environ.get("SIMUL_RESEARCH_ROOT", str(Path.home() / "Audio" / "cascade-research")))
_EVAL = Path(os.environ.get("SIMUL_EVAL_DATA_ROOT", str(_PROJECT / "data" / "eval")))
import sys, os, time, json, subprocess, math
import numpy as np, torch, torchaudio
ROOT=str(_RESEARCH)
sys.path.insert(0, f'{ROOT}/repos/CosyVoice')
sys.path.insert(0, f'{ROOT}/repos/CosyVoice/third_party/Matcha-TTS')
from cosyvoice.cli.cosyvoice import AutoModel
import pykakasi

prompt_wav=f'{ROOT}/repos/CosyVoice/asset/zero_shot_prompt.wav'
prompt_text='You are a helpful assistant.<|endofprompt|>希望你以后能够做的比我还好呦。'
kakasi=pykakasi.kakasi()
def to_katakana(s):
    return ''.join(item['kana'] for item in kakasi.convert(s))

LANGS = [
 ('zh','委员会在长时间讨论后批准了新预算。'),
 ('en','The committee approved the new budget after a long discussion.'),
 ('ja','委員会は長時間の議論の末、新しい予算を承認しました。'),
 ('ko','위원회는 오랜 논의 끝에 새 예산을 승인했습니다.'),
 ('de','Der Ausschuss genehmigte den neuen Haushalt nach einer langen Diskussion.'),
 ('es','El comité aprobó el nuevo presupuesto tras una larga discusión.'),
 ('fr','Le comité a approuvé le nouveau budget après une longue discussion.'),
 ('it','Il comitato ha approvato il nuovo bilancio dopo una lunga discussione.'),
 ('ru','Комитет утвердил новый бюджет после долгого обсуждения.'),
]
DIALECTS = [
 ('sichuan','四川话','我们今天下午去公园散步，顺便买点水果。'),
 ('canton','广东话','我们今天下午去公园散步，顺便买点水果。'),
 ('shanghai','上海话','我们今天下午去公园散步，顺便买点水果。'),
 ('dongbei','东北话','我们今天下午去公园散步，顺便买点水果。'),
 ('minnan','闽南话','我们今天下午去公园散步，顺便买点水果。'),
]
def vram():
    out=subprocess.check_output(['nvidia-smi','--query-gpu=memory.used,memory.free','--format=csv,noheader,nounits']).decode().strip()
    used,free=[int(x.strip()) for x in out.split(',')]
    return {'used_mib':used,'free_mib':free}
def spk_sim(m, path_a, path_b):
    try:
        with torch.inference_mode():
            ea=m.frontend._extract_spk_embedding(path_a).float().cpu()
            eb=m.frontend._extract_spk_embedding(path_b).float().cpu()
        return float(torch.nn.functional.cosine_similarity(ea,eb).item())
    except Exception as e:
        return None

def run_one(m, name, kind, text, outpath, instruct=None, prompt_text_arg=None):
    t0=time.perf_counter(); first=None; chunks=[]; nchunks=0
    if kind=='cross_lingual':
        gen=m.inference_cross_lingual('You are a helpful assistant.<|endofprompt|>'+text, prompt_wav, stream=True)
    elif kind=='instruct2':
        gen=m.inference_instruct2(text, instruct, prompt_wav, stream=True)
    elif kind=='zero_shot':
        gen=m.inference_zero_shot(text, prompt_text_arg, prompt_wav, stream=True)
    for j in gen:
        if first is None: first=(time.perf_counter()-t0)*1000
        chunks.append(j['tts_speech'].detach().cpu())
        nchunks+=1
    wall=time.perf_counter()-t0
    wav=torch.cat(chunks, dim=1) if len(chunks)>1 else chunks[0]
    torchaudio.save(outpath, wav, m.sample_rate)
    dur=wav.shape[1]/m.sample_rate
    return {'name':name,'kind':kind,'text':text,'out':outpath,'first_chunk_ms':round(first,1) if first else None,'wall_ms':round(wall*1000,1),'audio_dur_s':round(dur,2),'rtf':round(wall/dur,3) if dur>0 else None,'nchunks':nchunks,'spk_sim':spk_sim(m,prompt_wav,outpath),'vram':vram()}

if __name__=='__main__':
    t0=time.time(); m=AutoModel(model_dir=f'{ROOT}/weights/Fun-CosyVoice3-0.5B-2512'); print('loaded',round(time.time()-t0,2),'s',flush=True)
    print('load_vram',vram(),flush=True)
    # warmup
    for _ in m.inference_cross_lingual('You are a helpful assistant.<|endofprompt|>你好，这是一次预热测试。', prompt_wav, stream=False):
        pass
    print('warmup done',flush=True)
    results=[]
    for code,text in LANGS:
        path=f'{ROOT}/outputs/cosyvoice/lang_{code}.wav'
        try:
            if code=='ja':
                # CosyVoice3 expects Japanese in katakana for cross-lingual.
                use_text=to_katakana(text)
                r=run_one(m,f'lang_{code}','cross_lingual',use_text,path)
                r['input_text_original']=text; r['text_used']=use_text
            else:
                r=run_one(m,f'lang_{code}','cross_lingual',text,path)
            results.append(r); print('DONE',r['name'],r['first_chunk_ms'],r['rtf'],r['spk_sim'],flush=True)
        except Exception as e:
            print('FAIL',code,repr(e),flush=True)
    for code,label,text in DIALECTS:
        path=f'{ROOT}/outputs/cosyvoice/dialect_{code}.wav'
        try:
            r=run_one(m,f'dialect_{code}','instruct2',text,path,instruct=f'You are a helpful assistant. 请用{label}表达。<|endofprompt|>')
            r['dialect']=label; results.append(r); print('DONE',r['name'],r['first_chunk_ms'],r['rtf'],r['spk_sim'],flush=True)
        except Exception as e:
            print('FAIL',code,repr(e),flush=True)
    # zero-shot clone test (prompt text + prompt wav)
    path=f'{ROOT}/outputs/cosyvoice/clone_en.wav'
    try:
        r=run_one(m,'clone_en','zero_shot','The committee approved the new budget after a long discussion.',path,prompt_text_arg=prompt_text)
        r['clone']=True; results.append(r); print('DONE',r['name'],r['first_chunk_ms'],r['rtf'],r['spk_sim'],flush=True)
    except Exception as e:
        print('FAIL clone',repr(e),flush=True)
    summary={'model':'Fun-CosyVoice3-0.5B-2512','sample_rate':m.sample_rate,'load_vram':vram(),'max_alloc_gb':round(torch.cuda.max_memory_allocated()/1e9,2),'results':results}
    json.dump(summary,open(f'{ROOT}/outputs/cosyvoice/results.json','w'),ensure_ascii=False,indent=2)
    print('ALL DONE',len(results),'vram_end',vram(),'max_alloc_gb',summary['max_alloc_gb'],flush=True)
