"""Literal time/rank syntax; never supplies an analytical metric."""
import re
NUMBERS={'ek':1,'one':1,'do':2,'two':2,'teen':3,'three':3,'chaar':4,'four':4,'paanch':5,'five':5,'saat':7,'seven':7,'das':10,'ten':10,'pandrah':15,'fifteen':15,'bees':20,'twenty':20,'tees':30,'thirty':30,'saath':60,'sixty':60,'nabbe':90,'ninety':90}
SINGLE=(('today',r'\b(?:aaj|today)\b'),('yesterday',r'\b(?:kal|yesterday|guzishta din|guzishta roz)\b'),('current_month',r'\b(?:is mahine|is mahinay|is month|this month|current month)\b'),('previous_calendar_month',r'\b(?:pichlay mahine|pichle mahine|last month|previous month)\b'),('current_calendar_week',r'\b(?:is haftay|is hafte|this week|current week|is monday se)\b'),('previous_calendar_week',r'\b(?:pichlay haftay|pichle hafte|last week|previous week)\b'),('next_calendar_month',r'\b(?:aglay mahine|agle mahine|next month|next calendar month|aglay calendar month)\b'))
def time_mentions(q):
 q=' '.join(q.casefold().split());found=[]
 compound=bool(re.search(r'pehli tareekh se aaj|(?:month|mahine|mahinay) ke start se|month.to.date',q))
 for period,pattern in SINGLE:
  if re.search(pattern,q):found.append((period,None))
 if compound:
  found=[f for f in found if f[0]!='today'];found.append(('current_month',None))
 m=re.search(r'\b(last|previous|pichlay|pichle|next|aglay|agley|agle|coming)\s+(\d+|'+ '|'.join(NUMBERS)+r')\s+(?:din|days)\b',q)
 if m:
  text=m.group(2);days=int(text) if text.isdigit() else NUMBERS[text]
  found.append(('next_n_days' if m.group(1) in {'next','aglay','agley','agle','coming'} else 'last_n_days',days))
 return list(dict.fromkeys(found))
def repair(q,semantic):
 s=dict(semantic)
 if s.get('status')!='ready':return s
 mentions=time_mentions(q)
 if s['calculation']!='sales.compare_periods':
  if len(mentions)==1:s['period'],s['days']=mentions[0];s['comparison_period']=None
  elif not mentions:s.update(period='unspecified',days=None,comparison_period=None)
 if s['calculation'] in {'inventory.expired_batches','inventory.expired_batch_count'} and (not mentions or mentions==[('today',None)]):s.update(period='all_available',days=None)
 if s['calculation']=='sales.compare_periods':
  for newer,older in [('today','yesterday'),('current_month','previous_calendar_month'),('current_calendar_week','previous_calendar_week')]:
   if (newer,None) in mentions and (older,None) in mentions:s.update(period=newer,days=None,comparison_period=older)
 text=q.casefold()
 if re.search(r'\b(?:sab se zyada|highest|largest|maximum)\b',text):s.update(direction='desc',limit=s['limit'] or 1)
 if re.search(r'\b(?:sab se kam|lowest|smallest|minimum)\b',text):s.update(direction='asc',limit=s['limit'] or 1)
 top=re.search(r'\btop\s+(\d+)\b',text)
 if top:s.update(direction='desc',limit=int(top.group(1)))
 return s
