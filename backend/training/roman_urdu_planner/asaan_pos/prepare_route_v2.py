"""Prepare a closed-set route-code pilot; preserve the failed v1 experiment."""
import ast, hashlib, json, shutil, sys, zipfile
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import read
ROOT=Path(__file__).parent
OUT=ROOT/'route_v2'

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def replace(source,old,new):
    if old not in source:raise ValueError('Runner template changed: '+old[:60])
    return source.replace(old,new,1)

def main():
    decision_path=ROOT/'artifacts/route_v2_decision.json'
    if decision_path.exists() and json.loads(decision_path.read_text())['decision']=='NO_GO':
        raise ValueError('V2 failed measured benchmarks; rebuilding the identical GPU protocol is blocked. See artifacts/route_v2_decision.json.')
    OUT.mkdir(exist_ok=True)
    for folder in ['data','artifacts','tokenizer']:(OUT/folder).mkdir(exist_ok=True)
    rows=read(ROOT/'data/gpu_probe_train.jsonl')
    # The first pilot had only four accounting-policy examples. Add reviewed
    # training-only paraphrases, replacing surplus clarification examples to
    # preserve the budget and status balance. Never use evaluation wording.
    supplements=['Recorded sale lines ka gross munafa amount nikaal do.',
                 'Invoice line cost aur sales se overall gross margin report chahiye.',
                 'Har sold medicine ka gross profit rupees mein calculate kar dein.',
                 'Recorded billing par gross margin percentage ka hisaab do.']
    for i,question in enumerate(supplements):
        frequencies=Counter(r['answer']['reason'] for r in rows if r['answer']['status']=='clarification')
        largest=max(frequencies,key=frequencies.get)
        index=next(j for j,r in enumerate(rows) if r['answer']['status']=='clarification' and r['answer']['reason']==largest)
        rows[index]={'id':f'v2-accounting-{i}','question':question,'answer':{'status':'clarification','calculation':None,'reason':'clarify_accounting_policy:sales_returns_and_status'},'label_status':'reviewed','synthetic':True,'source':'New training-only paraphrase; gross profit requires unresolved returns/status accounting policy.'}
    routes=sorted({r['answer']['status']+'|'+(r['answer']['calculation'] if r['answer']['status']=='ready' else r['answer']['reason']) for r in rows})
    all_rows=read(ROOT/'data/gold_train.jsonl')+read(ROOT/'data/cpu_synthetic_train.jsonl')
    expected_routes={r['target']['status']+'|'+(r['target']['calculation'] if r['target']['status']=='ready' else r['target']['reason']) for r in all_rows}
    if set(routes)!=expected_routes:raise ValueError('Pilot misses training route classes')
    codebook={f'K{i:02d}':route for i,route in enumerate(routes)}
    inverse={v:k for k,v in codebook.items()}
    for r in rows:
        p=r['answer'];r['code']=inverse[p['status']+'|'+(p['calculation'] if p['status']=='ready' else p['reason'])]
    counts=Counter(r['code'] for r in rows)
    if min(counts.values())<5:raise ValueError('Too few examples for a route')
    held=set()
    for split in ['gold_validation','gold_test','cpu_audit_test','cpu_confirmation_test']:
        held.update(r['question'].strip().casefold() for r in read(ROOT/f'data/{split}.jsonl'))
    if any(r['question'].strip().casefold() in held for r in rows):raise ValueError('Evaluation overlap')
    (OUT/'data/train.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')
    (OUT/'codebook.json').write_text(json.dumps(codebook,indent=2),encoding='utf-8')
    for name in ['gold_validation','cpu_confirmation_test']:
        shutil.copyfile(ROOT/f'data/{name}.jsonl',OUT/f'data/{name}.jsonl')
    helpers=['cpu_planner.py','compact_planner.py','offline_quality_gate.py','deterministic_slot_repair.py','retrieval_candidates.py','calculation_catalog.json','schema.json','planner_policy.json']
    for name in helpers:shutil.copyfile(ROOT/name,OUT/name)
    shutil.copyfile(ROOT/'artifacts/cpu_planner.joblib',OUT/'artifacts/cpu_planner.joblib')
    # Tokenizer only: recover it locally, without downloading base weights.
    with zipfile.ZipFile(Path.home()/'Downloads/asaan_gpu_route_pilot_results.zip') as z:
        for name in ['tokenizer.json','tokenizer_config.json','special_tokens_map.json','added_tokens.json','chat_template.jinja']:
            (OUT/'tokenizer'/name).write_bytes(z.read('adapter/'+name))
    rules='''Choose one code for a Roman Urdu Asaan POS analytics question. Output only the code. Codes marked ready select calculations; clarification means a required basis/referent is missing; unsupported means unavailable semantics or operation. Never calculate totals or write SQL.
Invoice amount differs from invoice count. Batch lists differ from batch counts. Below reorder is strict; at-or-below includes equality. Expiry horizons differ from already-expired stock. Raw quantities across medicines cannot be summed or ranked without a consistent unit; per-product/unit reports and named-product quantities are allowed. Stock value needs purchase-cost or sale-price basis. Plain profit needs gross/net clarification. Gross profit needs unresolved accounting policy. Net profit, prescriptions/Rx, exact split-tender amounts, price trends and forecasts are unsupported. Generic purchases need date/status basis; explicit all-status orders and explicitly received/delivered prices are allowed.
Code meanings:\n'''
    cat=json.loads((ROOT/'calculation_catalog.json').read_text(encoding='utf-8'))
    catalog={c['id']:c for c in cat['calculations']}
    lines=[]
    for code,route in codebook.items():
        status,value=route.split('|',1)
        lines.append(code+' '+status+' '+value+((' '+catalog[value]['op']) if status=='ready' else ''))
    system=rules+'\n'.join(lines)
    source=(ROOT/'gpu_route_probe.py').read_text(encoding='utf-8')
    a=source.index("SYSTEM='''");b=source.index('\ndef signature',a)
    source=source[:a]+'SYSTEM='+repr(system)+'\nCODEBOOK=json.loads((ROOT/"codebook.json").read_text())\n'+source[b:]
    a=source.index('def check():');b=source.index('\ndef main():',a)
    source=source[:a]+'''def check():
    manifest=json.loads((ROOT/'readiness.json').read_text())
    if manifest['decision']!='READY_FOR_GPU_TEST':raise ValueError('Offline gate failed')
    for name,value in manifest['files'].items():
        if signature(ROOT/name)!=value:raise ValueError('File changed after preflight: '+name)
    rows=read(ROOT/'data/train.jsonl')
    print('V2 offline gate passed:',len(rows),'rows;',len(CODEBOOK),'route codes; no GPU used',flush=True)
    return rows
''' +source[b:]
    a=source.index("    review=ROOT/'artifacts/gpu_route_pilot_decision.json'");b=source.index('    if not 1<=args.max_steps',a)
    source=source[:a]+source[b:]
    source=source.replace('default=80','default=96').replace('<=80','<=96').replace('80 optimizer steps','96 optimizer steps').replace("ROOT/'artifacts/gpu_route_probe'","ROOT/'artifacts/route_code_probe'").replace("'data/gpu_probe_train.jsonl'","'data/train.jsonl'").replace("'artifacts/gpu_probe_preflight.json'","'readiness.json'")
    source=replace(source,'AutoTokenizer.from_pretrained(MODEL)','AutoTokenizer.from_pretrained(ROOT/"tokenizer",local_files_only=True)')
    source=replace(source,'tokenize=True,add_generation_prompt=True)','tokenize=True,add_generation_prompt=True,return_dict=False)')
    source=replace(source,"json.dumps(r['answer'],ensure_ascii=False,separators=(',',':'))+tokenizer.eos_token","r['code']+tokenizer.eos_token")
    source=source.replace('>1536','>2048')
    # Finite-token trie: illegal codes and malformed JSON cannot be generated.
    before="    dataset=[]"
    source=replace(source,before,'''    paths=[tokenizer(code,add_special_tokens=False)['input_ids']+[tokenizer.eos_token_id] for code in CODEBOOK]
    def allowed_tokens(batch_id,input_ids):
        suffix=input_ids.tolist()[prompt_length:]
        next_ids={path[len(suffix)] for path in paths if len(path)>len(suffix) and path[:len(suffix)]==suffix}
        return sorted(next_ids) or [tokenizer.eos_token_id]
    dataset=[]''')
    source=replace(source,"                    with torch.inference_mode():tokens=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),max_new_tokens=96,do_sample=False,pad_token_id=tokenizer.pad_token_id)","                    prompt_length=ids.shape[1]\n                    with torch.inference_mode():tokens=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),max_new_tokens=12,do_sample=False,pad_token_id=tokenizer.pad_token_id,prefix_allowed_tokens_fn=allowed_tokens)")
    # prompt_length must live in the enclosing main scope for the trie callback.
    source=replace(source,'    def evaluate(phase):','    prompt_length=0\n    def evaluate(phase):\n        nonlocal prompt_length')
    a=source.index('                    try:\n',source.index('    def evaluate'));b=source.index("                    result={'id'",a)
    source=source[:a]+'''                    code=raw.strip()
                    decision=CODEBOOK.get(code)
                    if decision is None:plan=cpu.abstain('clarification','clarify_plan:invalid_code')
                    else:plan=cpu.predict(row['question'],scope,route_decision=decision)
''' +source[b:]
    source=replace(source,"'raw_route':raw}","'raw_route':raw,'predicted_code':code,'decoded_route':decision}")
    source=replace(source,"            report[name]={'metrics':benchmark(results),'results':results}",'''            metrics=benchmark(results);metrics['gpu_gate']['gpu_used']=True
            raw_status=sum(x['decoded_route'] is not None and x['decoded_route'].split('|',1)[0]==x['expected']['status'] for x in results)/len(results)
            ready=[x for x in results if x['expected']['status']=='ready']
            raw_calc=sum(x['decoded_route']=='ready|'+x['expected']['calculation'] for x in ready)/len(ready)
            report[name]={'metrics':metrics,'raw_status_accuracy':raw_status,'raw_ready_calculation_accuracy':raw_calc,'results':results}''')
    source=source.replace("'note':'Experimental paired route-only pilot. The CPU catalog/slot expander is identical before and after training.'","'note':'V2 constrained route-code pilot; no CPU route fallback. Same learned slot expansion in both phases. Authored development evaluation, not production certification.'")
    ast.parse(source)
    (OUT/'route_probe_v2.py').write_text(source,encoding='utf-8')
    from transformers import AutoTokenizer
    tokenizer=AutoTokenizer.from_pretrained(OUT/'tokenizer',local_files_only=True)
    paths=[tokenizer(code,add_special_tokens=False)['input_ids']+[tokenizer.eos_token_id] for code in codebook]
    callback=next(n for n in ast.walk(ast.parse(source)) if isinstance(n,ast.FunctionDef) and n.name=='allowed_tokens')
    namespace={'paths':paths,'prompt_length':1,'tokenizer':tokenizer}
    exec(compile(ast.Module(body=[callback],type_ignores=[]),'<constraint>','exec'),namespace)
    class FakeIDs:
        def __init__(self,values):self.values=values
        def tolist(self):return self.values
    for path in paths:
        for i,token in enumerate(path):
            actual=namespace['allowed_tokens'](0,FakeIDs([123]+path[:i]))
            expected=sorted({p[i] for p in paths if len(p)>i and p[:i]==path[:i]})
            if actual!=expected or token not in actual:raise ValueError('Constrained generation prefix failed')
    lengths=[]
    for r in rows:
        prefix=tokenizer.apply_chat_template([{'role':'system','content':system},{'role':'user','content':json.dumps({'question':r['question'],'schema_id':'asaan_pos_group_v1'},ensure_ascii=False)}],tokenize=True,add_generation_prompt=True,return_dict=False)
        if not isinstance(prefix,list) or len(prefix)<100 or not all(isinstance(t,int) for t in prefix):raise ValueError('Chat template did not return token IDs')
        target=tokenizer(r['code']+tokenizer.eos_token,add_special_tokens=False)['input_ids']
        if not target or len(prefix)+len(target)>2048:raise ValueError('Invalid supervision length')
        if tokenizer.decode(tokenizer(r['code'],add_special_tokens=False)['input_ids'])!=r['code']:raise ValueError('Code roundtrip failed')
        lengths.append(len(prefix)+len(target))
    # 96 x 8 = 768: a complete shuffled pass, unlike the first pilot.
    files=[p for p in OUT.rglob('*') if p.is_file() and '__pycache__' not in str(p) and p.name not in {'readiness.json'} and 'route_code_probe' not in str(p)]
    manifest={'decision':'READY_FOR_GPU_TEST','gpu_used':False,'protocol':'v2 constrained single-code route classification','training_n':len(rows),'status_counts':dict(Counter(r['answer']['status'] for r in rows)),'route_classes':len(codebook),'minimum_examples_per_class':min(counts.values()),'longest_sequence':max(lengths),'target_tokens_max':max(len(tokenizer(c,add_special_tokens=False)['input_ids']) for c in codebook),'all_code_prefix_constraints_checked':True,'optimizer_steps_cap':96,'examples_seen_at_cap':768,'eval_overlap':0,'evaluation_role':'existing authored development questions, previously inspected; not a new blind test','files':{p.relative_to(OUT).as_posix():digest(p) for p in files},'limitations':'Structural and coverage gates only. Semantic Qwen accuracy must be measured on GPU; previous adapter remains NO_GO.'}
    (OUT/'readiness.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    cells=[]
    def cell(kind,text):
        c={'cell_type':kind,'metadata':{},'source':text.splitlines(True)}
        if kind=='code':c.update(outputs=[],execution_count=None)
        cells.append(c)
    cell('markdown','# Asaan POS Qwen route pilot V2\nPredict one valid route code, expand to JSON deterministically. Fresh adapter; maximum 96 updates (one pass of 768 balanced examples). The previous adapter failed. This redesigned experiment is ready for testing, not production. Use a T4 GPU runtime. No automatic second run.')
    cell('code','from google.colab import files\nfrom pathlib import Path\nimport os, zipfile\nuploaded=files.upload()\nbundle=next(n for n in uploaded if "route_v2_bundle" in n and n.endswith(".zip"))\nwith zipfile.ZipFile(bundle) as z:\n    for i in z.infolist():\n        if not (Path("/content")/i.filename).resolve().is_relative_to(Path("/content")): raise ValueError("Unsafe path")\n    z.extractall("/content")\nos.chdir("/content/asaan_route_v2")')
    cell('code','%pip uninstall -y torchao\n%pip install -q "transformers>=4.51,<5" "peft>=0.15,<1" accelerate "scikit-learn==1.9.0"')
    cell('code','!python route_probe_v2.py --check-data')
    cell('code','!python route_probe_v2.py --max-steps 96')
    cell('code','import json\nOUT=Path("artifacts/route_code_probe").resolve()\nr=json.loads((OUT/"results.json").read_text())\nfor split in ["validation","confirmation"]:\n    print("\\n",split)\n    for phase in ["baseline","adapter"]:\n        m=r[phase][split]["metrics"]\n        print(phase,"precision",m["status"]["ready_precision"],"recall",m["status"]["ready_recall"],"exact-ready",m["plan_slots"]["exact_compact_plan_rate_on_ready"],"gate",m["gpu_gate"])')
    cell('code','RESULT=Path("/content/asaan_route_v2_results.zip")\nwith zipfile.ZipFile(RESULT,"w",zipfile.ZIP_DEFLATED) as z:\n    for p in (OUT/"adapter").rglob("*"):\n        if p.is_file():z.write(p,p.relative_to(OUT).as_posix())\n    z.write(OUT/"results.json","results.json")\n    z.write("codebook.json","codebook.json")\n    z.write("readiness.json","readiness.json")\nfiles.download(str(RESULT))')
    (ROOT/'Asaan_POS_Route_V2.ipynb').write_text(json.dumps({'cells':cells,'metadata':{'kernelspec':{'name':'python3','display_name':'Python 3'},'accelerator':'GPU'},'nbformat':4,'nbformat_minor':5},indent=2),encoding='utf-8')
    with zipfile.ZipFile(ROOT/'asaan_route_v2_bundle.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in files+[OUT/'readiness.json']:z.write(p,'asaan_route_v2/'+p.relative_to(OUT).as_posix())
    print(json.dumps({k:v for k,v in manifest.items() if k!='files'},indent=2))
if __name__=='__main__':main()
