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
SYSTEM='Choose one code for a Roman Urdu Asaan POS analytics question. Output only the code. Codes marked ready select calculations; clarification means a required basis/referent is missing; unsupported means unavailable semantics or operation. Never calculate totals or write SQL.\nInvoice amount differs from invoice count. Batch lists differ from batch counts. Below reorder is strict; at-or-below includes equality. Expiry horizons differ from already-expired stock. Raw quantities across medicines cannot be summed or ranked without a consistent unit; per-product/unit reports and named-product quantities are allowed. Stock value needs purchase-cost or sale-price basis. Plain profit needs gross/net clarification. Gross profit needs unresolved accounting policy. Net profit, prescriptions/Rx, exact split-tender amounts, price trends and forecasts are unsupported. Generic purchases need date/status basis; explicit all-status orders and explicitly received/delivered prices are allowed.\nCode meanings:\nK00 clarification clarify_accounting_policy:sales_returns_and_status\nK01 clarification clarify_inventory_value_basis:purchase_cost_or_sale_price\nK02 clarification clarify_profit_basis:gross_or_net\nK03 clarification clarify_purchase_basis:sent_or_received\nK04 clarification clarify_purchase_basis_and_status\nK05 clarification clarify_purchase_status:sent_status_code_unmapped\nK06 clarification clarify_referent:product\nK07 clarification clarify_reorder_scope:batch_or_product\nK08 clarification clarify_threshold:critical_stock\nK09 clarification clarify_time_range:since_last_year\nK10 clarification clarify_unit_basis:cross_product_quantity\nK11 clarification clarify_unit_basis:cross_product_quantity_ranking\nK12 clarification clarify_unit_basis:pack_or_sub_item\nK13 ready balances.customer sum\nK14 ready balances.supplier sum\nK15 ready expenses.total sum\nK16 ready inventory.at_or_below_reorder_batch_count count_distinct_where_field_lte_field\nK17 ready inventory.batch_at_or_below_reorder filter_field_lte_field\nK18 ready inventory.batch_below_reorder filter_field_lt_field\nK19 ready inventory.below_reorder_batch_count count_distinct_where_field_lt_field\nK20 ready inventory.estimated_sale_value inventory_value\nK21 ready inventory.expired_batch_count count_distinct\nK22 ready inventory.expired_batches select_rows\nK23 ready inventory.near_expiry_batch_count count_distinct\nK24 ready inventory.near_expiry_batches select_rows\nK25 ready inventory.near_expiry_quantity sum\nK26 ready inventory.near_expiry_stock_value inventory_value\nK27 ready inventory.on_hand_quantity sum\nK28 ready inventory.value_at_purchase_cost inventory_value\nK29 ready inventory.zero_stock_products sum_by_product_condition\nK30 ready purchases.last_received_unit_price latest_by_date\nK31 ready purchases.order_total sum\nK32 ready sales.compare_periods compare_sum_across_periods\nK33 ready sales.invoice_count count_distinct\nK34 ready sales.invoice_total sum\nK35 ready sales.line_subtotal sum\nK36 ready sales.units_recorded sum\nK37 unsupported unsupported_missing_amount:split_tender\nK38 unsupported unsupported_missing_concept:operating_expense_allocation\nK39 unsupported unsupported_missing_concept:supplier_due_date\nK40 unsupported unsupported_operation:counterfactual_forecast\nK41 unsupported unsupported_operation:demand_forecast\nK42 unsupported unsupported_operation:price_trend_not_in_plan_catalog\nK43 unsupported unsupported_unmapped_semantics:INVOICE_MODE'
CODEBOOK=json.loads((ROOT/"codebook.json").read_text())

def signature(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def check():
    manifest=json.loads((ROOT/'readiness.json').read_text())
    if manifest['decision']!='READY_FOR_GPU_TEST':raise ValueError('Offline gate failed')
    for name,value in manifest['files'].items():
        if signature(ROOT/name)!=value:raise ValueError('File changed after preflight: '+name)
    rows=read(ROOT/'data/train.jsonl')
    print('V2 offline gate passed:',len(rows),'rows;',len(CODEBOOK),'route codes; no GPU used',flush=True)
    return rows

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check-data',action='store_true');parser.add_argument('--max-steps',type=int,default=96);parser.add_argument('--output',type=Path,default=ROOT/'artifacts/route_code_probe');args=parser.parse_args()
    rows=check()
    if args.check_data:return
    if not 1<=args.max_steps<=96:raise ValueError('This pilot is capped at 96 optimizer steps')
    out=args.output;out.mkdir(parents=True,exist_ok=True)
    if (out/'results.json').exists():raise ValueError('Completed pilot already exists; review its results before requesting another run')
    run_signature={'training':signature(ROOT/'data/train.jsonl'),'script':signature(__file__),'preflight':signature(ROOT/'readiness.json'),'max_steps':args.max_steps,'model':MODEL}
    config_path=out/'run_config.json'
    if config_path.exists() and json.loads(config_path.read_text())!=run_signature:raise ValueError('Output directory belongs to a different experiment')
    config_path.write_text(json.dumps(run_signature),encoding='utf-8')
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from peft import LoraConfig,PeftModel,get_peft_model
    if not torch.cuda.is_available():raise ValueError('Use a Colab GPU runtime')
    if torch.cuda.get_device_properties(0).total_memory<8*1024**3:raise ValueError('This float16 pilot needs an 8 GB or larger GPU. The local 4 GB device can run the CPU planner.')
    random.seed(17);torch.manual_seed(17)
    tokenizer=AutoTokenizer.from_pretrained(ROOT/"tokenizer",local_files_only=True)
    if tokenizer.pad_token_id is None:tokenizer.pad_token=tokenizer.eos_token
    def prefix(question):return tokenizer.apply_chat_template([{'role':'system','content':SYSTEM},{'role':'user','content':json.dumps({'question':question,'schema_id':'asaan_pos_group_v1'},ensure_ascii=False)}],tokenize=True,add_generation_prompt=True,return_dict=False)
    paths=[tokenizer(code,add_special_tokens=False)['input_ids']+[tokenizer.eos_token_id] for code in CODEBOOK]
    def allowed_tokens(batch_id,input_ids):
        suffix=input_ids.tolist()[prompt_length:]
        next_ids={path[len(suffix)] for path in paths if len(path)>len(suffix) and path[:len(suffix)]==suffix}
        return sorted(next_ids) or [tokenizer.eos_token_id]
    dataset=[]
    for r in rows:
        prompt=prefix(r['question']);target=tokenizer(r['code']+tokenizer.eos_token,add_special_tokens=False)['input_ids']
        if not target or len(prompt)+len(target)>2048:raise ValueError('Empty/overlong supervision; no truncation is allowed')
        dataset.append((prompt+target,[-100]*len(prompt)+target))
    print('Longest supervised sequence:',max(len(x[0]) for x in dataset),'; every target has non-masked tokens',flush=True)
    model=AutoModelForCausalLM.from_pretrained(MODEL,torch_dtype=torch.float16).to('cuda')
    cpu=CPUPlanner.load(ROOT/'artifacts/cpu_planner.joblib');scope=grouped_schema()
    evaluations={n:read(ROOT/f'data/{p}.jsonl') for n,p in [('validation','gold_validation'),('confirmation','cpu_confirmation_test')]}
    prompt_length=0
    def evaluate(phase):
        nonlocal prompt_length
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
                    prompt_length=ids.shape[1]
                    with torch.inference_mode():tokens=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),max_new_tokens=12,do_sample=False,pad_token_id=tokenizer.pad_token_id,prefix_allowed_tokens_fn=allowed_tokens)
                    raw=tokenizer.decode(tokens[0,ids.shape[1]:],skip_special_tokens=True)
                    code=raw.strip()
                    decision=CODEBOOK.get(code)
                    if decision is None:plan=cpu.abstain('clarification','clarify_plan:invalid_code')
                    else:plan=cpu.predict(row['question'],scope,route_decision=decision)
                    result={'id':row['id'],'question':row['question'],'expected':compact_from_full(row['target']),'predicted':plan,'raw_route':raw,'predicted_code':code,'decoded_route':decision}
                    with cache_path.open('a',encoding='utf-8') as f:f.write(json.dumps(result,ensure_ascii=False)+'\n')
                results.append(result)
                if (i+1)%10==0:print(phase,name,i+1,'/',len(items),flush=True)
            metrics=benchmark(results);metrics['gpu_gate']['gpu_used']=True
            raw_status=sum(x['decoded_route'] is not None and x['decoded_route'].split('|',1)[0]==x['expected']['status'] for x in results)/len(results)
            ready=[x for x in results if x['expected']['status']=='ready']
            raw_calc=sum(x['decoded_route']=='ready|'+x['expected']['calculation'] for x in ready)/len(ready)
            report[name]={'metrics':metrics,'raw_status_accuracy':raw_status,'raw_ready_calculation_accuracy':raw_calc,'results':results}
        return report
    base_report=evaluate('base')
    config=LoraConfig(r=8,lora_alpha=16,lora_dropout=.05,target_modules=['q_proj','v_proj'],task_type='CAUSAL_LM')
    model=get_peft_model(model,config);model.gradient_checkpointing_enable();model.enable_input_require_grads();model.config.use_cache=False
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=2e-4)
    scaler=torch.cuda.amp.GradScaler();order=list(range(len(dataset)));random.Random(17).shuffle(order);losses=[]
    start=0;checkpoint=out/'training_state.pt'
    if checkpoint.exists():
        state=torch.load(checkpoint,map_location='cpu',weights_only=True)
        if state['training_sha256']!=signature(ROOT/'data/train.jsonl') or state['max_steps']!=args.max_steps:raise ValueError('Resume configuration changed')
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
            torch.save({'step':step+1,'losses':losses,'optimizer':optimizer.state_dict(),'scaler':scaler.state_dict(),'training_sha256':signature(ROOT/'data/train.jsonl'),'max_steps':args.max_steps},checkpoint)
            model.save_pretrained(out/'adapter');tokenizer.save_pretrained(out/'adapter')
    model.config.use_cache=True;adapter_report=evaluate('adapter')
    results={'base_model':MODEL,'optimizer_steps':args.max_steps,'train_n':len(rows),'losses':losses,'baseline':base_report,'adapter':adapter_report,'note':'V2 constrained route-code pilot; no CPU route fallback. Same learned slot expansion in both phases. Authored development evaluation, not production certification.'}
    (out/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Pilot finished. Inspect paired metrics before any longer training run.',flush=True)
if __name__=='__main__':main()
