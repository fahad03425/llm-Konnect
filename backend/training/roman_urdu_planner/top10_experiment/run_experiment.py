"""A real LoRA experiment: exact training questions and unseen wording scored separately."""
import json, re, zipfile
from pathlib import Path
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM, Trainer, TrainingArguments
from peft import LoraConfig, get_peft_model

ROOT = Path(__file__).resolve().parent
MODEL = 'Qwen/Qwen2.5-1.5B-Instruct'
SYSTEM = '''Convert Roman Urdu pharmacy questions to JSON. Output exactly four keys: status, operation, period, reason.
status: ready or clarification. For ready: reason=null. Operations: invoice_total, invoice_count, compare_invoice_totals, largest_invoice.
Periods: today, previous_friday, month_to_date, today_vs_yesterday. Invoice total means sum of recorded GRAND_TOTAL, all statuses; it is not net sales or cash collected. Largest invoice means max GRAND_TOTAL. Comparison means today's recorded invoice total versus yesterday's.
For clarification: operation=null, period=null. Reasons: morning_start_time (subah start not defined), payment_allocation_policy (cash/online allocation unconfirmed), return_policy (how returns affect totals unconfirmed), net_sales_policy (net sales policy unconfirmed). A request for today's total across small sales still means all invoices; do not invent a small-amount threshold. Never answer with numbers or SQL. Return JSON only.'''

def prompt(q):
    return tokenizer.apply_chat_template([{'role':'system','content':SYSTEM},{'role':'user','content':q}],tokenize=False,add_generation_prompt=True)

def score(model, rows):
    model.eval()
    results=[]
    for row in rows:
        inputs=tokenizer(prompt(row['question']),return_tensors='pt').to('cuda')
        with torch.inference_mode():
            ids=model.generate(**inputs,max_new_tokens=120,do_sample=False,pad_token_id=tokenizer.eos_token_id)
        raw=tokenizer.decode(ids[0,inputs.input_ids.shape[1]:],skip_special_tokens=True)
        try:
            predicted=json.loads(re.search(r'\{.*\}',raw,re.S).group())
        except (ValueError,AttributeError): predicted=None
        results.append({**row,'predicted':predicted,'raw':raw,'exact':predicted==row['target']})
    return {'exact':sum(r['exact'] for r in results),'total':len(results),'results':results}

class Pairs(torch.utils.data.Dataset):
    def __init__(self,rows):
        self.items=[]
        for row in rows:
            p=tokenizer(prompt(row['question']),add_special_tokens=False)['input_ids']
            c=tokenizer(json.dumps(row['target'],separators=(',',':'))+tokenizer.eos_token,add_special_tokens=False)['input_ids']
            assert len(p)+len(c)<=1024, 'Example too long; do not truncate labels'
            self.items.append({'input_ids':p+c,'attention_mask':[1]*(len(p)+len(c)),'labels':[-100]*len(p)+c})
    def __len__(self):return len(self.items)
    def __getitem__(self,i):return self.items[i]

def collate(rows):
    assert len(rows)==1
    return {key:torch.tensor([value]) for key,value in rows[0].items()}

if __name__=='__main__':
    if not torch.cuda.is_available():raise SystemExit('Enable a Colab GPU before running. No training was performed.')
    torch.manual_seed(42)
    tokenizer=AutoTokenizer.from_pretrained(MODEL)
    tokenizer.pad_token=tokenizer.eos_token
    model=AutoModelForCausalLM.from_pretrained(MODEL,torch_dtype=torch.float16).to('cuda')
    train=json.loads((ROOT/'train.json').read_text(encoding='utf-8'))
    unseen=json.loads((ROOT/'unseen.json').read_text(encoding='utf-8'))
    baseline={'training_questions':score(model,train),'unseen_wording':score(model,unseen)}
    (ROOT/'base_report.json').write_text(json.dumps(baseline,indent=2),encoding='utf-8')
    model=get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=0.0,target_modules=['q_proj','v_proj'],task_type='CAUSAL_LM'))
    model.config.use_cache=False
    args=TrainingArguments(output_dir=str(ROOT/'checkpoints'),num_train_epochs=20,per_device_train_batch_size=1,gradient_accumulation_steps=2,learning_rate=2e-4,fp16=True,gradient_checkpointing=True,gradient_checkpointing_kwargs={'use_reentrant':False},logging_steps=10,save_strategy='no',report_to='none',seed=42)
    trainer=Trainer(model=model,args=args,train_dataset=Pairs(train),data_collator=collate)
    trainer.train()
    model.config.use_cache=True
    out=ROOT/'adapter';model.save_pretrained(out);tokenizer.save_pretrained(out)
    after={'training_questions':score(model,train),'unseen_wording':score(model,unseen)}
    (ROOT/'adapter_report.json').write_text(json.dumps(after,indent=2),encoding='utf-8')
    for name in ['training_questions','unseen_wording']:
        print(name,'base',baseline[name]['exact'],'/10; adapter',after[name]['exact'],'/10')
    result=ROOT/'top10_results.zip'
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file():z.write(p,p.relative_to(ROOT))
        for name in ['base_report.json','adapter_report.json','train.json','unseen.json','run_experiment.py']:z.write(ROOT/name,name)
    print('Saved',result,'This is an experiment, not an app activation or production qualification.')
