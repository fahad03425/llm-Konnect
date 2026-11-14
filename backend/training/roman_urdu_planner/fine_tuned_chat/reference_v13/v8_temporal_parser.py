"""Conservative explicit-calendar parser. No question IDs or model gold used.

Only independent unambiguous phrases are admitted; conflicting periods,
negation and multiple requested periods abstain. This is an optional interface
experiment, not a production executor and not a replacement for raw scoring.
"""
import re

MONTHS={'january':'01','february':'02','march':'03','april':'04','may':'05','june':'06',
        'july':'07','august':'08','september':'09','october':'10','november':'11','december':'12'}
NUMBERS={'aik':1,'ek':1,'do':2,'teen':3,'chaar':4,'char':4,'panch':5,'paanch':5,'chay':6,'chhe':6,
         'saat':7,'aath':8,'nau':9,'das':10,'pandrah':15,'satrah':17,'atharah':18,'bees':20,'tees':30,'nabbe':90}
N=r'(?:[1-9][0-9]{0,3}|'+'|'.join(NUMBERS)+')'
def number(x):return int(x) if x.isdigit() else NUMBERS[x]

def parse_time(question):
    q=' '.join(question.casefold().replace('–','-').split())
    # No interpretation of negated dates or two-output timing without a full
    # compositional parse; don't pick one match and discard the other.
    if re.search(r'\b(?:nahi|nahin|not|except)\b',q):return None
    # A whole-week/month match must not erase a narrower day/clock boundary.
    if re.search(r'\b(?:aakhri|akhri|pehli|pehle|tareekh|first|same date|dopahar|baje)\b|\d:\d',q):return None
    found=[]
    for pattern,code in [
        (r'\b(?:pichlay|pichle|previous|last|past) (?:calendar )?(?:haftay|hafte|week) (?:ke (?:start|monday) )?se (?:abhi|ab) tak\b','previous_week_to_now'),
        (r'\b(?:is|current|this) (?:calendar )?(?:haftay|hafte|week)\b','current_week'),
        (r'\b(?:pichlay|pichle|previous|last|past) (?:calendar )?(?:haftay|hafte|week)\b','previous_week'),
        (r'\b(?:is|current|this) (?:calendar )?(?:mahine|month)\b','current_month'),
        (r'\b(?:pichlay|pichle|previous|last|past) (?:calendar )?(?:mahine|month)\b','previous_month'),
        (r'\b(?:is|current|this) (?:calendar )?(?:quarter|teen mahi)\b','current_quarter'),
        (r'\b(?:is saal|current year|this year) (?:mein )?ab tak\b|\byear.to.date\b|\bis saal january se ab tak\b|\bthis year so far\b','year_to_date'),
        (r'\baaj\b|\btoday\b','today'),
        (r'\bkal guzray din\b|\byesterday\b','yesterday'),
        (r'\b(?:aanay wala|aanay walay|aglay|future) kal\b|\btomorrow\b','tomorrow'),
        (r'\b(?:aglay|agle|next) (?:calendar )?(?:mahine|month)\b','next_month'),
        (r'\b(?:pichlay|previous|last) (?:jumay|jumma|friday)\b','previous_weekday:4'),
        (r'\b(?:pichlay|previous|last) (?:somwar|monday)\b','previous_weekday:0'),
    ]:
        for match in re.finditer(pattern,q):found.append((match.span(),code))
    for pattern,prefix,max_n in [
        (r'\b(?:pichlay|pichle|last|past) ('+N+r') (?:calendar )?(?:din|days)\b','last_days',9999),
        (r'\b(?:aglay|agle|next) ('+N+r') (?:din|days)\b','next_days',9999),
        (r'\b(?:pichlay|pichle|last|past) ('+N+r') (?:calendar )?(?:mahino|mahinon|mahine|months)\b','last_months',99),
    ]:
        for match in re.finditer(pattern,q):
            n=number(match[1])
            if n>max_n:return None
            found.append((match.span(),f'{prefix}:{n}'))
    named=[]
    for match in re.finditer(r'\b('+'|'.join(MONTHS)+r')\b',q):named.append((match.span(),match[1],MONTHS[match[1]]))
    if named:
        # Day ranges and holiday windows need a richer parser; do not collapse them to a whole month.
        if re.search(r'\d|\b(?:tareekh|date|aakhri|pehli|se ab tak)\b',q):return None
        if len(named)==2 and re.search(r'\b(?:compare|muqable|farq|comparison)\b',q):
            return {'code':f'month_compare:{named[0][2]}:{named[1][2]}','year_explicit':bool(re.search(r'\bis saal\b|\bthis year\b',q)),'rule':'named_month_comparison'}
        if len(named)==1 and not found:
            return {'code':'month:'+named[0][2],'year_explicit':bool(re.search(r'\bis saal\b|\bthis year\b',q)),'rule':'named_month'}
        return None
    if re.search(r'\b(?:compare|comparison|muqable|versus|vs)\b',q):return None
    if re.search(r'\bkal\b',q) and not re.search(r'kal guzray din|(?:aanay wala|aanay walay|aglay|future) kal',q):return None
    # A specific nested period may contain a shorter pattern. Suppress only
    # matches whose entire span is contained in a more specific match.
    kept=[(span,code) for span,code in found if not any(a<=span[0] and b>=span[1] and (a,b)!=span for (a,b),other in found)]
    codes={code for span,code in kept}
    if len(codes)!=1:return None
    return dict(code=codes.pop(),year_explicit=True,rule='unique_explicit_period')

def apply_time(question,prediction):
    import copy
    if not isinstance(prediction,dict) or prediction.get('metric')=='multi_request' or 'selection' in prediction.get('filters',{}):return prediction,[]
    resolved=parse_time(question)
    if not resolved:return prediction,[]
    p=copy.deepcopy(prediction);changes=[]
    if p.get('time')!=resolved['code']:changes.append('explicit_time_override');p['time']=resolved['code']
    # Do not clear any missing-information flag from a potentially wrong
    # metric/entity prediction. Supplying a period alone does not make a plan
    # answerable. Named months without a year remain unresolved.
    needs=set(p.get('needs',[]))
    if not resolved['year_explicit']:needs.add('year')
    p['needs']=sorted(needs)
    return p,changes
