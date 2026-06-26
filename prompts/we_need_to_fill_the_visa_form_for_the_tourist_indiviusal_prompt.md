NAVIGATION — IMPORTANT:

FIRST — CHECK IF THE FORM IS ALREADY OPEN:
Before doing any navigation, look at the current page.
If you can already see form input fields (surname, passport number, dropdowns, etc.),
the form is already open. In that case SKIP ALL navigation steps below and go
straight to filling the fields.

If the form is NOT yet open, follow these steps:
Step 1 — Navigate to: https://eta.gov.lk/etaslvisa/etaNavServ

BLANK PAGE: After any navigation click that should load the form, call wait(seconds=3).
If the page is still blank after waiting, wait 3 more seconds — do NOT re-navigate.
The page will load. Only re-navigate if the blank persists after 2 waits.

Note: Assuming direct navigation to the form page as the first step for filling the visa application.

DATE FORMAT — IMPORTANT:
This form uses YYYY-MM-DD format (month first, then day, then year).
Do NOT use DD/MM/YYYY.

DO NOT WRITE FILES — IMPORTANT:
Do NOT create, write, or modify any files (todo.md, notes.txt, etc.) to track your progress.
Do NOT use write_file, replace_file, or any file operation during form filling.
Fill the form fields directly and only use browser actions.

CLEAR FIELDS BEFORE TYPING — IMPORTANT:
If any field already has a default or pre-filled value, clear it before typing:
  1. Click the field to focus it.
  2. Press Ctrl+A to select all, then Backspace to delete.
  3. Confirm the field is empty, then type the new value in one go.

PASSPORT IMAGE — IMPORTANT:
The passport image is saved at: /home/user/autowser/uploads/passport.jpg
Use the `read_file` action to read this file. The model can see images — read the file
and extract the following fields directly from the passport image:
  - SURNAME
  - GIVEN_NAMES
  - DATE_OF_BIRTH
  - PASSPORT_NUMBER
  - NATIONALITY
  - GENDER
  - PASSPORT_ISSUE_DATE
  - PASSPORT_EXPIRY_DATE
Do NOT ask for confirmation — read the file and use the extracted values directly.

# ── PAGE 1 FIELDS ──────────────────────────────────────────────────

# surname
input: id=surname, text=RATHORE, clear=True

# othernames
input: id=othernames, text=ANIRUDH SINGH, clear=True

# title
select_dropdown: id=title, text=MR

# bdate + Re-Enter bdate — set both in ONE evaluate
# IMPORTANT: verify return value shows both fields filled (not empty)
evaluate: (function(){ var _f='bdate+reenteredbdate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('bdate'),'2000-07-01'); sd(document.getElementById('reenteredbdate'),'2000-07-01'); return 'bdate='+document.getElementById('bdate').value+' reenteredbdate='+document.getElementById('reenteredbdate').value; })() 
# If return value shows empty ('bdate='), re-run the same evaluate once more.

# gender
select_dropdown: id=gender, text=Male

# national
select_dropdown: id=national, text=INDIAN

# conbirth
select_dropdown: id=conbirth, text=INDIA

# occupation
input: id=occupation, text=Software Engineer, clear=True

# passportno
input: id=passportno, text=X6337086, clear=True

# reenteredpassportno
input: id=reenteredpassportno, text=X6337086, clear=True

# pidate
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='pidate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('pidate'),'2023-06-23'); return 'pidate='+document.getElementById('pidate').value; })() 
# If return value shows empty ('pidate='), re-run the same evaluate once more.

# pedate
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='pedate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('pedate'),'2033-06-22'); return 'pedate='+document.getElementById('pedate').value; })() 
# If return value shows empty ('pedate='), re-run the same evaluate once more.

# redDep — SKIP (value='no', not enabling checkbox)

# dSurname — SKIP (parent 'redDep' is disabled/no)

# dOthernames — SKIP (parent 'redDep' is disabled/no)

# dDobDate — SKIP (parent 'redDep' is disabled/no)

# reEnteredDDobDate — SKIP (parent 'redDep' is disabled/no)

# dGender — SKIP (parent 'redDep' is disabled/no)

# relationship — SKIP (parent 'redDep' is disabled/no)

# btnAddDep — SKIP (parent 'redDep' is disabled/no)

# fromDeparture
select_dropdown: id=fromDeparture, text=INDIA

# RequestedVisaDays — React-controlled select
# Use playwright_focus_and_arrowdown: it installs a MutationObserver guard,
# then uses Playwright's real CDP-level focus + isTrusted ArrowDown keyboard event.
# The action returns the selected option text and idx so you can verify.
playwright_focus_and_arrowdown: selector=#RequestedVisaDays, presses=1
# Expected result contains 'idx=1' if successful.
# If result shows 'idx=0', call it once more with presses=1.
# IMPORTANT: attempt AT MOST 2 times total, then move on to the next field.
# NOTE: React native setter

# iadate
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='iadate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('iadate'),'2026-07-15'); return 'iadate='+document.getElementById('iadate').value; })() 
# If return value shows empty ('iadate='), re-run the same evaluate once more.

# puofvisit
select_dropdown: id=puofvisit, text=M.I.C.E Tourism (Meetings

# depcity
input: id=depcity, text=Mumbai, clear=True

# airline
input: id=airline, text=IndiGo, clear=True

# flightno
input: id=flightno, text=6E-501, clear=True

# addone
input: id=addone, text=1,JAIN COLONY, clear=True

# addtwo
input: id=addtwo, text=PAOTA B ROAD, clear=True

# city
input: id=city, text=JODHPUR, clear=True

# state
input: id=state, text=RAJASTHAN, clear=True

# zipcode
input: id=zipcode, text=342006, clear=True

# adcountry
select_dropdown: id=adcountry, text=INDIA

# addinsl
input: id=addinsl, text=No. 12, clear=True

# remLen2 — SKIP (no element id; display-only widget)

# email
input: id=email, text=testuser@example.com, clear=True

# reenteremail
input: id=reenteremail, text=testuser@example.com, clear=True

# telephon
input: id=telephon, text=+911234567890, clear=True

# mobileno
input: id=mobileno, text=+919876543210, clear=True

# faxno
input: id=faxno, text=+911234567891, clear=True

# QN1 — SKIP (answer is 'False', not clicking Yes radio)

# QN1
click: id=vlrNQN1

# QN2 — SKIP (answer is 'no', not clicking Yes radio)

# QN2
click: id=vlrNQN2

# QN3 — SKIP (answer is 'False', not clicking Yes radio)

# QN3
click: id=vlrNQN3

# conf — SKIP (no element id; display-only widget)

# submitButton
input: id=submitButton, text=, clear=True

# touristReferenceNo
input: id=touristReferenceNo, text=, clear=True



AFTER CLICKING NEXT — IF PAGE DOES NOT ADVANCE:
Step 1 — Check ALL date field values (do this first):
  evaluate: (function(){ var ids=['bdate', 'reenteredbdate', 'pidate', 'pedate', 'iadate']; var r={}; ids.forEach(function(id){var el=document.getElementById(id); r[id]=el?el.value:'missing';}); return JSON.stringify(r); })()
  If ANY date field is empty, re-run its evaluate to re-set it, then click Next again.

Step 2 — Check for visible validation errors:
  evaluate: (function(){ var errs=[]; document.querySelectorAll('input,select,textarea').forEach(function(el){ var s=window.getComputedStyle(el); if(s.borderColor.indexOf('255, 0')>=0||el.classList.contains('error')||el.classList.contains('invalid')){ errs.push(el.id||el.name); } }); return JSON.stringify(errs)||'no visible errors'; })()

Step 3 — Check for hidden validation messages:
  evaluate: (function(){ var msgs=[]; document.querySelectorAll('span,div,p').forEach(function(el){ var t=(el.innerText||'').trim(); if(t&&t.length<200&&(t.toLowerCase().includes('required')||t.toLowerCase().includes('invalid'))&&el.children.length===0){ msgs.push({id:el.id,text:t,vis:window.getComputedStyle(el).display}); } }); return JSON.stringify(msgs.slice(0,10)); })()

Fix any empty or flagged fields, then click Next again.


## Structured Data


- `SURNAME`: `RATHORE` ← text

- `GIVEN_NAMES`: `ANIRUDH SINGH` ← text

- `TITLE`: `MR` ← dropdown

- `DATE_OF_BIRTH`: `2000-07-01` ← YYYY-MM-DD

- `GENDER`: `M` ← dropdown

- `NATIONALITY`: `INDIAN` ← dropdown

- `COUNTRY_OF_BIRTH`: `INDIA` ← dropdown

- `OCCUPATION`: `Software Engineer` ← text

- `PASSPORT_NUMBER`: `X6337086` ← text

- `PASSPORT_ISSUE_DATE`: `2023-06-23` ← YYYY-MM-DD

- `PASSPORT_EXPIRY_DATE`: `2033-06-22` ← YYYY-MM-DD

- `HAS_DEPENDENTS`: `no` ← boolean

- `COUNTRY_OF_DEPARTURE`: `INDIA` ← dropdown

- `REQUESTED_VISA_DAYS`: `30` ← dropdown

- `INTENDED_ARRIVAL_DATE`: `2026-07-15` ← YYYY-MM-DD

- `PURPOSE_OF_VISIT`: `M.I.C.E Tourism (Meetings` ← dropdown

- `DEPARTURE_CITY`: `Mumbai` ← text

- `AIRLINE`: `IndiGo` ← text

- `FLIGHT_NUMBER`: `6E-501` ← text

- `ADDRESS_LINE_1`: `1,JAIN COLONY` ← text

- `ADDRESS_LINE_2`: `PAOTA B ROAD` ← text

- `CITY`: `JODHPUR` ← text

- `STATE`: `RAJASTHAN` ← text

- `ZIP_CODE`: `342006` ← text

- `COUNTRY`: `INDIA` ← dropdown

- `SRI_LANKA_ACCOMMODATION_ADDRESS`: `No. 12` ← textarea

- `EMAIL`: `testuser@example.com` ← email

- `TELEPHONE_NUMBER`: `+911234567890` ← phone

- `MOBILE_NUMBER`: `+919876543210` ← phone

- `FAX_NUMBER`: `+911234567891` ← phone

- `QUESTION_1_ANSWER`: `False` ← boolean

- `QUESTION_2_ANSWER`: `no` ← boolean

- `QUESTION_3_ANSWER`: `False` ← boolean

- `CONFIRM_DECLARATION`: `true` ← boolean