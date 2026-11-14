"""Capped LoRA route experiment; CPU planner expands the remaining plan fields.

Use --check-data before assigning a GPU. The GPU run refuses a stale preflight,
empty supervision, overlong targets, or a second completed run in the same output.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import random
import re
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import CPUPlanner,read,grouped_schema,benchmark,feature_text
from compact_planner import CALCS,compact_from_full
ROOT=Path(__file__).parent
MODEL='Qwen/Qwen2.5-1.5B-Instruct'
SYSTEM='''You interpret Roman Urdu analytics questions for the attached Asaan POS database group. Return JSON with exactly status, calculation, reason. Never calculate values or generate SQL.
Ready: an allowed calculation directly answers the request; reason is empty. Clarification: a required choice or product referent is missing. Unsupported: the requested concept or operation is unavailable. Non-ready calculation is null.
Distinguish invoice grand totals from product line subtotals, counts from lists, strictly below reorder from at-or-below. Product quantities must preserve product/unit boundaries; raw cross-product totals or rankings need clarification. Named-product quantities and per-product/unit reports are ready. Unnamed 'is dawa' needs clarification. Inventory value needs a cost/sale-price choice. Profit without gross/net basis needs clarification; gross profit/margin need unresolved accounting policy. Net profit, prescriptions/Rx, exact split-tender amounts, price trends, forecasts/counterfactuals and overdue aging are unsupported. Generic purchase wording needs date/status basis; explicit all-status totals and named actually received/delivered prices are ready. Critical stock needs a numeric threshold; product-versus-batch reorder ambiguity needs clarification.
Calculation IDs are exact, case-sensitive strings. Copy every ID including its namespace prefix exactly; never shorten it or substitute a similar calculation. If uncertain, use clarification. For example, return {"status":"ready","calculation":"inventory.expired_batch_count","reason":""} for a count, and "inventory.expired_batches" for a list.
Operation distinctions: count/kitne/ginti/tadaad asks for a count, while list/names/IDs asks for rows. Reorder "below/less than" is strict; "equal ya below/at or below" includes equality. Expiry horizons must be preserved. Never answer a cross-product quantity sum or quantity ranking unless one common unit is explicitly requested; product/unit breakdowns are safe. Profit without an executable profit calculation must not be routed to an inventory value.
Allowed ready calculations (exact ID, intent, operation, short meaning):
'''+json.dumps([{'id':c['id'],'intent':c['intent'],'op':c['op'],'meaning':c.get('definition','')[:110]} for c in CALCS.values() if c['state'].startswith('ready')],separators=(',',':'))

def signature(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def check():
    gate=json.loads((ROOT/'artifacts/gpu_probe_preflight.json').read_text(encoding='utf-8'))
    if gate['decision']!='GO':raise ValueError('CPU benchmarks do not permit this GPU experiment')
    if signature(ROOT/'artifacts/cpu_planner.joblib')!=gate['model_sha256']:raise ValueError('CPU model changed after preflight')
    for name,digest in gate['behavior_file_sha256'].items():
        if signature(ROOT/name)!=digest:raise ValueError('Planner behavior changed: '+name)
    for name,digest in gate['training_file_sha256'].items():
        if signature(ROOT/'data'/name)!=digest:raise ValueError('Training source changed: '+name)
    rows=read(ROOT/'data/gpu_probe_train.jsonl')
    held=set()
    for key,name in [('validation','gold_validation'),('confirmation','cpu_confirmation_test')]:
        path=ROOT/f'data/{name}.jsonl'
        if signature(path)!=gate['benchmarks'][key]['evaluation_sha256']:raise ValueError('Evaluation changed: '+name)
        held.update(r['question'].strip().lower() for r in read(path))
    if len({r['question'].strip().lower() for r in rows})!=len(rows):raise ValueError('Duplicate pilot questions')
    if any(r['question'].strip().lower() in held for r in rows):raise ValueError('Training/evaluation overlap')
    for r in rows:
        p=r['answer']
        if r.get('label_status')!='reviewed' or p['status'] not in {'ready','clarification','unsupported'}:raise ValueError('Unreviewed/invalid GPU training label')
        if p['status']=='ready' and (p['calculation'] not in CALCS or not CALCS[p['calculation']]['state'].startswith('ready')):raise ValueError('Non-executable ready target')
        if p['status']!='ready' and p['calculation'] is not None:raise ValueError('Refusal has an executable target')
    from collections import Counter
    counts=Counter(r['answer']['status'] for r in rows)
    if set(counts)!={'ready','clarification','unsupported'} or max(counts.values())!=min(counts.values()):raise ValueError('Pilot requires equal status counts')
    print('Preflight GO; balanced training',dict(counts),'; GPU use for this check: none',flush=True)
    return rows

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check-data',action='store_true');parser.add_argument('--max-steps',type=int,default=80);parser.add_argument('--output',type=Path,default=ROOT/'artifacts/gpu_route_probe');args=parser.parse_args()
    rows=check()
    if args.check_data:return
    review=ROOT/'artifacts/gpu_route_pilot_decision.json'
    if review.exists() and json.loads(review.read_text(encoding='utf-8')).get('decision')=='NO_GO':
        raise ValueError('The previous paired GPU pilot missed benchmarks. Do not spend more GPU on this protocol; use the validated CPU planner until an offline redesign is ready.')
    if not 1<=args.max_steps<=80:raise ValueError('This pilot is capped at 80 optimizer steps')
    out=args.output;out.mkdir(parents=True,exist_ok=True)
    if (out/'results.json').exists():raise ValueError('Completed pilot already exists; review its results before requesting another run')
    run_signature={'training':signature(ROOT/'data/gpu_probe_train.jsonl'),'script':signature(__file__),'preflight':signature(ROOT/'artifacts/gpu_probe_preflight.json'),'max_steps':args.max_steps,'model':MODEL}
    config_path=out/'run_config.json'
    if config_path.exists() and json.loads(config_path.read_text())!=run_signature:raise ValueError('Output directory belongs to a different experiment')
    config_path.write_text(json.dumps(run_signature),encoding='utf-8')
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from peft import LoraConfig,PeftModel,get_peft_model
    if not torch.cuda.is_available():raise ValueError('Use a Colab GPU runtime')
    if torch.cuda.get_device_properties(0).total_memory<8*1024**3:raise ValueError('This float16 pilot needs an 8 GB or larger GPU. The local 4 GB device can run the CPU planner.')
    random.seed(17);torch.manual_seed(17)
    tokenizer=AutoTokenizer.from_pretrained(MODEL)
    if tokenizer.pad_token_id is None:tokenizer.pad_token=tokenizer.eos_token
    def prefix(question):return tokenizer.apply_chat_template([{'role':'system','content':SYSTEM},{'role':'user','content':json.dumps({'question':question,'schema_id':'asaan_pos_group_v1'},ensure_ascii=False)}],tokenize=True,add_generation_prompt=True)
    dataset=[]
    for r in rows:
        prompt=prefix(r['question']);target=tokenizer(json.dumps(r['answer'],ensure_ascii=False,separators=(',',':'))+tokenizer.eos_token,add_special_tokens=False)['input_ids']
        if not target or len(prompt)+len(target)>1536:raise ValueError('Empty/overlong supervision; no truncation is allowed')
        dataset.append((prompt+target,[-100]*len(prompt)+target))
    print('Longest supervised sequence:',max(len(x[0]) for x in dataset),'; every target has non-masked tokens',flush=True)
    model=AutoModelForCausalLM.from_pretrained(MODEL,torch_dtype=torch.float16).to('cuda')
    cpu=CPUPlanner.load(ROOT/'artifacts/cpu_planner.joblib');scope=grouped_schema()
    evaluations={n:read(ROOT/f'data/{p}.jsonl') for n,p in [('validation','gold_validation'),('confirmation','cpu_confirmation_test')]}
    def evaluate(phase):
        model.eval();report={}
        for name,items in evaluations.items():
            cache_path=out/f'{phase}_{name}_progress.jsonl';cached={}
            if cache_path.exists():
                for line in cache_path.read_text(encoding='utf-8').splitlines():
                    item=json.loads(line);cached[item['id']]=item
            results=[]
            for i,row in enumerate(items):
                if row['id'] in cached:result=cached[row['id']]
                else:
                    ids=torch.tensor([prefix(row['question'])],device='cuda')
                    with torch.inference_mode():tokens=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),max_new_tokens=96,do_sample=False,pad_token_id=tokenizer.pad_token_id)
                    raw=tokenizer.decode(tokens[0,ids.shape[1]:],skip_special_tokens=True)
                    try:
                        match=re.search(r'\{.*\}',raw,re.S);p=json.loads(match.group(0) if match else raw)
                        if set(p)!={'status','calculation','reason'} or p['status'] not in {'ready','clarification','unsupported'}:raise ValueError()
                        if p['status']=='ready':
                            if p['calculation'] not in CALCS:
                                aliases=[key for key in CALCS if key.endswith('.'+str(p['calculation']))]
                                if len(aliases)==1:p['calculation']=aliases[0]
                            if p['calculation'] not in CALCS or not CALCS[p['calculation']]['state'].startswith('ready'):raise ValueError()
                            decision='ready|'+p['calculation']
                        else:decision=p['status']+'|'+str(p['reason'])
                        classes=set(cpu.route.model.classes_) if cpu.route.model is not None else {cpu.route.constant}
                        if decision not in classes:decision=cpu.route.predict(feature_text(row['question']))
                        plan=cpu.predict(row['question'],scope,route_decision=decision)
                    except (ValueError,TypeError,KeyError):
                        decision=cpu.route.predict(feature_text(row['question']))
                        plan=cpu.predict(row['question'],scope,route_decision=decision)
                    result={'id':row['id'],'question':row['question'],'expected':compact_from_full(row['target']),'predicted':plan,'raw_route':raw}
                    with cache_path.open('a',encoding='utf-8') as f:f.write(json.dumps(result,ensure_ascii=False)+'\n')
                results.append(result)
                if (i+1)%10==0:print(phase,name,i+1,'/',len(items),flush=True)
            report[name]={'metrics':benchmark(results),'results':results}
        return report
    base_report=evaluate('base')
    config=LoraConfig(r=8,lora_alpha=16,lora_dropout=.05,target_modules=['q_proj','v_proj'],task_type='CAUSAL_LM')
    model=get_peft_model(model,config);model.gradient_checkpointing_enable();model.enable_input_require_grads();model.config.use_cache=False
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4)
    scaler=torch.cuda.amp.GradScaler();order=list(range(len(dataset)));random.Random(17).shuffle(order);losses=[]
    start=0;checkpoint=out/'training_state.pt'
    if checkpoint.exists():
        state=torch.load(checkpoint,map_location='cpu',weights_only=True)
        if state['training_sha256']!=signature(ROOT/'data/gpu_probe_train.jsonl') or state['max_steps']!=args.max_steps:raise ValueError('Resume configuration changed')
        from peft import set_peft_model_state_dict
        adapter=torch.load(out/'adapter_state.pt',map_location='cpu',weights_only=True);set_peft_model_state_dict(model,adapter)
        optimizer.load_state_dict(state['optimizer']);scaler.load_state_dict(state['scaler']);start=state['step'];losses=state['losses']
    model.train();accumulation=8
    for step in range(start,args.max_steps):
        optimizer.zero_grad(set_to_none=True);mean_loss=0.
        for j in range(accumulation):
            ids,labels=dataset[order[(step*accumulation+j)%len(order)]]
            with torch.cuda.amp.autocast(dtype=torch.float16):
                loss=model(input_ids=torch.tensor([ids],device='cuda'),attention_mask=torch.ones((1,len(ids)),device='cuda',dtype=torch.long),labels=torch.tensor([labels],device='cuda')).loss
            if not torch.isfinite(loss):raise ValueError('Non-finite loss; stop the pilot')
            mean_loss+=loss.item()/accumulation;scaler.scale(loss/accumulation).backward()
        scaler.unscale_(optimizer);torch.nn.utils.clip_grad_norm_(model.parameters(),1.);scaler.step(optimizer);scaler.update();losses.append(mean_loss)
        print('Step',step+1,'/',args.max_steps,'loss',round(mean_loss,4),flush=True)
        if (step+1)%20==0 or step+1==args.max_steps:
            from peft import get_peft_model_state_dict
            torch.save(get_peft_model_state_dict(model),out/'adapter_state.pt')
            torch.save({'step':step+1,'losses':losses,'optimizer':optimizer.state_dict(),'scaler':scaler.state_dict(),'training_sha256':signature(ROOT/'data/gpu_probe_train.jsonl'),'max_steps':args.max_steps},checkpoint)
            model.save_pretrained(out/'adapter');tokenizer.save_pretrained(out/'adapter')
    model.config.use_cache=True;adapter_report=evaluate('adapter')
    results={'base_model':MODEL,'optimizer_steps':args.max_steps,'train_n':len(rows),'losses':losses,'baseline':base_report,'adapter':adapter_report,'note':'Experimental paired route-only pilot. The CPU catalog/slot expander is identical before and after training.'}
    (out/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Pilot finished. Inspect paired metrics before any longer training run.',flush=True)
if __name__=='__main__':main()
