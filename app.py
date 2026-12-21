import json
import os
import random
import time
import re
import urllib.request
import threading
from collections import defaultdict, deque
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

import server
from scenario_playbooks import PLAYBOOKS, LEVEL_DNA
from org_training import ORG_TRAINING
from scenario_factory import SCENARIO_FAMILIES
from additional_authorities import ADDITIONAL_PROFILES, ADDITIONAL_TRAINING, ADDITIONAL_PLAYBOOKS, ADDITIONAL_FAMILIES

# Extend the verified authority registry before any UI/API route reads it.
server.ORG_PROFILES.update(ADDITIONAL_PROFILES)
ORG_TRAINING.update(ADDITIONAL_TRAINING)
PLAYBOOKS.update(ADDITIONAL_PLAYBOOKS)
SCENARIO_FAMILIES.update(ADDITIONAL_FAMILIES)

BASE_ACTOR=server.actor_prompt
BASE_SCORE=server.score
VERSION='V4.9'
server.CASES.clear()
RECENT=defaultdict(lambda: deque(maxlen=80))
FAMILY_SEEN=defaultdict(lambda: defaultdict(int))
GEN_COUNTER=defaultdict(int)

NATURAL_REPLACEMENTS={'לא-גרפי':'','לא גרפי':'','ברמה כללית בלבד':'','ברמה כללית':'','ללא תיאור גרפי':'','ללא מידע מבצעי':'','ללא פרטים מבצעיים':'','מבלי להיכנס לפרטים מבצעיים':'','מבלי לעסוק בשיטות':''}
BAD_TITLE_ENDINGS={'אותו','אותה','אותם','אחד','אחת','של','עם','בלי','לאותו','לאותה','באותו','באותה','שלא','שהיה','שהייתה','אשר','את','על','אל','מן','מול','בין'}
BAD_TITLE_PHRASES=['שלוש גרסאות לאותו','שתי גרסאות לאותו','האירוע בתחום','אדם מרכזי','תרחיש חדש','תיק חקירה']

def clean_text(s):
    s=s or ''
    for a,b in NATURAL_REPLACEMENTS.items():s=s.replace(a,b)
    s=re.sub(r'\s+([,.;:])',r'\1',s);s=re.sub(r'\s{2,}',' ',s)
    return s.strip(' ,;')

def words(s):return [x for x in re.split(r'\s+',clean_text(s)) if x and x not in ['—','-']]
def norm(s):return ' '.join(re.sub(r'[^\w\u0590-\u05ff ]',' ',clean_text(s).lower()).split())

def valid_title(s):
    ws=words(s);n=norm(s)
    return 1<=len(ws)<=3 and ws[-1] not in BAD_TITLE_ENDINGS and not any(p in n for p in BAD_TITLE_PHRASES) and len(''.join(ws))>=5

def fallback_title(f):
    key=f.get('key','');mapping={
      'card_fraud':'עסקאות באישון לילה','business_burglary':'הקופה הריקה','employee_theft':'חוסר במשמרת','online_fraud':'המוכר שנעלם','forgery':'החתימה המזויפת','violence_versions':'גרסאות סותרות','public_order':'אחרי ההתקהלות',
      'missing_weapon':'הנשק החסר','missing_ammo':'פער בספירה','property_theft':'בין שתי משמרות','procurement':'הזמנה חריגה','service_forgery':'המסמך ששונה','vehicle_versions':'הדקות החסרות',
      'terror_link':'הקשר הסמוי','assistance':'החוליה החסרה','post_event':'אחרי האירוע','foreign_contact':'הקשר הזר','intent_general':'האמירה החריגה','identity_gap':'שני שמות',
      'conflicting_reports':'דוחות סותרים','timestamp_gap':'הדקות החסרות','source_quality':'מקור בספק','report_chain':'שרשרת הדיווח','human_vs_system':'מול המערכת',
      'false_invoice':'החשבונית החריגה','related_companies':'שתי חברות','undeclared_income':'המחזור החסר','expenses':'רישום כפול','commercial_smuggling':'מטען לא תואם',
      'residence':'הכתובת השנייה','income':'העבודה החסרה','documents':'התלוש החריג','employer':'הדיווח החסר','household':'שתי הצהרות',
      'bid_coordination':'המכרז המתואם','price_coordination':'מחיר זהה','market_allocation':'חלוקת השוק','competitor_contact':'השיחה החסרה',
      'insider':'לפני ההודעה','late_report':'הדיווח המאוחר','misleading_representation':'המצגת החסרה','officer_activity':'פעולה חריגה',
      'billing_after_cancel':'החיוב שנמשך','misleading_ad':'האותיות הקטנות','sales_promises':'ההבטחה שנעלמה','complaint_pattern':'אותה תלונה',
      'origin':'משלוח בלי מקור','missing_docs':'ארגזים בלי מסמך','illegal_tree':'כריתה בלי היתר','animal_trade':'משלוח לא תואם',
      'post_event_signature':'החתימה המאוחרת','known_defect':'הליקוי הידוע','training':'ההדרכה החסרה','contractor':'מי היה אחראי',
      'waste':'המשאית בלילה','water':'הנחל השתנה','air':'תלונות מול דוח','hazard_docs':'המסמך החסר',
      'wildlife':'עקבות ליד הרכב','possession':'כלוב בלי היתר','reserve_damage':'השביל האסור','protected_value':'הפריט בדוכן',
      'unauthorized_access':'מי פתח','external_disclosure':'הקובץ שיצא','purpose_mismatch':'שימוש אחר','incident_report':'הדוח החסר'}
    t=mapping.get(key,'');original=clean_text(f.get('title',''))
    return t if valid_title(t) else (original if valid_title(original) else 'תיק חדש')

def case_too_similar(org,c):
    nt=norm(c.get('title',''));nb=set(norm(c.get('brief','')).split())
    for old in RECENT[org]:
        if nt and nt==norm(old.get('title','')):return True
        ob=set(norm(old.get('brief','')).split())
        if nb and ob and len(nb&ob)/max(1,min(len(nb),len(ob)))>.82:return True
    return False

def remember(org,c,family):
    RECENT[org].append({'title':c.get('title',''),'brief':c.get('brief',''),'level':c.get('level',''),'family':family});FAMILY_SEEN[org][family]+=1

def family_candidates(org):return sorted(SCENARIO_FAMILIES.get(org) or [],key=lambda f:(FAMILY_SEEN[org][f['key']],random.random()))
def recent_text(org):
    xs=list(RECENT[org])[-20:];return 'אין תיקים קודמים.' if not xs else '\n'.join(f"- {x['level']}: {x['title']} — {x['brief'][:150]}" for x in xs)

def fast_ai(messages,tokens=900,json_mode=False,timeout=25):
    key=getattr(server,'KEY','');model=getattr(server,'MODEL','gpt-5.6-luna')
    if not key:return None
    try:
        payload={'model':model,'messages':messages,'max_completion_tokens':tokens}
        if model.startswith('gpt-5'):payload['reasoning_effort']='low'
        if json_mode:payload['response_format']={'type':'json_object'}
        req=urllib.request.Request('https://api.openai.com/v1/chat/completions',data=json.dumps(payload).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        return json.loads(urllib.request.urlopen(req,timeout=timeout).read())['choices'][0]['message']['content'].strip()
    except Exception as e:print('FAST AI',repr(e));return None

def untouched_family_fallback(org,level,profile):
    # Prefer an untouched family, but always return a case when families
    # exist: a ready local case beats a stuck screen.
    ordered=sorted(family_candidates(org),key=lambda f:FAMILY_SEEN[org][f['key']])
    fallback=None
    names=['נועם לוי','מיכל אדרי','אורי שדה','טל בן־דוד','הילה רוזן','עמית פרץ','רועי אלון','שני כהן','יואב מלכה','ליאת שרון','אסף דהן','מרב גולן','דור אוחיון','ענבר שפירא','גיא חדד','רותם עזריה']
    for f in ordered:
        person=f['person'];brief=clean_text(f['brief'])
        old=person.split(',')[0].strip()
        if old and old in brief:
            new=random.choice([n for n in names if n!=old]);brief=brief.replace(old,new);person=person.replace(old,new)
        c={'title':fallback_title(f),'level':level,'org':org,'person':person,'status':f['status'],'procedure':profile['kind'],'brief':brief,'legal':'יש לפעול לפי סמכות הגוף והדין הפומבי הרלוונטי, להגדיר את מעמד האדם ולבחון שינוי במעמד אם העובדות מצדיקות זאת.','truth':'לתרחיש קיימת אמת עובדתית קבועה. אין להסיק אשמה רק מן הפער הראשוני, וכל פרט חדש חייב להתיישב עם עובדות התיק.','facts':f"התיק כולל ציר זמן, גרסאות ומסמכים קונקרטיים. רמת {level}: {LEVEL_DNA.get(level,LEVEL_DNA['בינוני'])}"}
        if fallback is None:fallback=(c,f['key'])
        if not case_too_similar(org,c):return c,f['key']
    return fallback if fallback else (None,None)

def ai_case(org,level,profile,f,previous,attempt):
    training=ORG_TRAINING.get(org,{});pb=PLAYBOOKS.get(org,{});level_dna=LEVEL_DNA.get(level,LEVEL_DNA['בינוני'])
    shape={'title':'','level':level,'org':org,'person':'','status':'','procedure':profile['kind'],'brief':'','legal':'','truth':'','facts':''}
    GEN_COUNTER[org]+=1;nonce=f"{GEN_COUNTER[org]}-{random.randint(100000,999999)}"
    prompt=f'''צור תיק חקירה חדש לחלוטין עבור {org}. מזהה ייחודי: {nonce}.
אסור לחזור על עלילה, אדם, כותרת, ציר זמן או שילוב הראיות שכבר הופיעו:\n{previous}
משפחת השראה: {f['key']}. מותר להשתמש שוב במשפחה שכבר הופיעה, אבל האירוע עצמו חייב להיות חדש: אדם אחר, מקום אחר, זמן אחר, ראיות אחרות וסתירה אחרת.
ייעוד: {profile['mandate']}\nDNA: {pb.get('investigative_dna','')}\nחומרים אופייניים: {', '.join(training.get('evidence') or [])}\nרמה: {level} — {level_dna}

כותרת: 1–3 מילים בלבד, קצרה, טבעית ומסקרנת; צירוף שלם, לא משפט שנחתך. brief 70–110 מילים, מקצועי וטבעי, עם שם ותפקיד, זמן, מקום, אירוע מוגדר, 2–4 ראיות/מסמכים, גרסה ראשונית ופער חקירתי. truth קבוע; facts 6–9 עובדות. הרמות הן עלילות שונות ולא אותה עלילה עם תוספת מורכבות. אין ביטויי מטא כגון "לא גרפי", "ברמה כללית", "ללא מידע מבצעי", "אדם מרכזי" או "בתחום הרשות". מגבלות בטיחות נשארות מאחורי הקלעים; בתיקי ביטחון/צבא אין פרטי גישה, אבטחה, אחסון, שימוש באמצעי לחימה, יעד, אמצעי, מסלול, התחמקות, שיבוש או שיטות מסווגות.
החזר JSON בלבד: {json.dumps(shape,ensure_ascii=False)}'''
    raw=fast_ai([{'role':'system','content':prompt}],650,True,25)
    if not raw:return None
    try:
        c=json.loads(raw);req=['title','person','status','brief','legal','truth','facts']
        if not all(isinstance(c.get(k),str) and c[k].strip() for k in req):return None
        if not valid_title(c['title']):c['title']=fallback_title(f)
        banned=['אדם מרכזי','בתחום הרשות','אירוע קונקרטי','מקום הקשור לפעילות הרשות','לא גרפי','לא-גרפי','ברמה כללית','ללא מידע מבצעי','ללא פרטים מבצעיים']
        for x in banned:
            c['brief']=c['brief'].replace(x,'');c['person']=c['person'].replace(x,'')
        c['brief']=clean_text(c['brief']);c['org']=org;c['level']=level;c['procedure']=profile['kind']
        return None if case_too_similar(org,c) else c
    except Exception as e:print('PARSE',repr(e));return None

POOL=defaultdict(deque);POOL_LOCK=threading.Lock();POOL_FILLING=set();POOL_TARGET=2
def _pool_fill(org,level):
    profile=server.ORG_PROFILES.get(org)
    try:
        fails=0
        while fails<2:
            with POOL_LOCK:
                if len(POOL[(org,level)])>=POOL_TARGET:break
            c=None
            for f in family_candidates(org)[:2]:
                c=ai_case(org,level,profile,f,recent_text(org),1)
                if c:
                    with POOL_LOCK:POOL[(org,level)].append((c,f['key']))
                    break
            if not c:fails+=1
    finally:
        with POOL_LOCK:POOL_FILLING.discard((org,level))
def pool_refill(org,level):
    with POOL_LOCK:
        if (org,level) in POOL_FILLING or len(POOL[(org,level)])>=POOL_TARGET:return
        POOL_FILLING.add((org,level))
    threading.Thread(target=_pool_fill,args=(org,level),daemon=True).start()
def resilient_generate_case(org,level='בינוני'):
    # Instant: serve a pre-generated AI case from the pool when available,
    # otherwise a local case immediately. AI generation refills the pool in
    # the background, so the user never waits for the model.
    profile=server.ORG_PROFILES.get(org)
    if not profile:return None
    with POOL_LOCK:
        pooled=POOL[(org,level)].popleft() if POOL[(org,level)] else None
    pool_refill(org,level)
    if pooled:
        c,key=pooled;remember(org,c,key);return c
    c,key=untouched_family_fallback(org,level,profile)
    if c:remember(org,c,key);return c
    return None

def organization_actor_prompt(c):
    t=ORG_TRAINING.get(c.get('org'),{});return BASE_ACTOR(c)+f'''\n\nהתנהגות ייחודית: {t.get('interview','התנהג באופן טבעי ועקבי.')}\nאל תמסור הכול בבת אחת. שאלה כללית מקבלת תשובה כללית; שאלה מדויקת יכולה לחשוף פרט מדויק. אל תחזור על מידע ללא צורך. אל תמציא ראיה, אדם, מסמך או אירוע שלא הוגדרו בתיק.'''

def organization_score(c,h):
    r=BASE_SCORE(c,h);t=ORG_TRAINING.get(c.get('org'),{})
    if t:r['organization_assessment']={'organization':c.get('org'),'focus':t.get('evaluate',[]),'summary':'האם החוקר מיפה את העובדות, זיהה פערים, הצליב מקורות, בדק חלופות ופעל בהתאם לאופי החקירה של הרשות.'}
    return r

class H(server.H):
    def do_GET(self):
      p=urlparse(self.path).path
      if p=='/api/version':return self.out({'version':VERSION,'authorities':len(server.ORG_PROFILES),'max_title_words':3,'semantic_title_validation':True,'cross_level_duplicate_guard':True,'repeat_family_allowed_new_plot_only':True,'generation_attempts':2,'generation_mode':'instant-pool','recent_memory':80})
      if p=='/api/training':return self.out([{'org':o,'investigative_dna':PLAYBOOKS.get(o,{}).get('investigative_dna',''),'focus':t.get('evaluate',[]),'evidence':t.get('evidence',[]),'level_dna':LEVEL_DNA} for o,t in ORG_TRAINING.items()])
      return super().do_GET()

server.generate_case=resilient_generate_case;server.actor_prompt=organization_actor_prompt;server.score=organization_score
if __name__=='__main__':
 os.chdir(server.ROOT);print('INVESTIGA V4.9 AUTHORITY EXPANSION')
 for _lvl in ['בסיסי','בינוני','מתקדם']:pool_refill('משטרת ישראל',_lvl)
 ThreadingHTTPServer(('0.0.0.0',server.PORT),H).serve_forever()
