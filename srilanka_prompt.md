goto https://eta.gov.lk/etaslvisa/etaNavServ and fill the Tourist Individual ETA application form. Do not submit the form.

NAVIGATION — IMPORTANT:
Step 1 — The site first shows a Terms & Conditions page with a radio button labelled "I Agree" (name=terms). Click that radio button, then click the "Proceed" or "Next" button to continue.
Step 2 — You will land on the application type selection page. It shows a left sidebar with three categories: Tourist ETA, Business Purpose ETA, Transit ETA. Under "Tourist ETA" there are three links: Apply for an Individual, Apply for a Group, Apply for a Third Party.
Step 3 — Click "Apply for an Individual" under "Tourist ETA".
Step 4 — IMPORTANT: After clicking "Apply for an Individual", the page may appear blank for several seconds while the form loads. Follow this exact procedure:
  a) After clicking, call wait(seconds=5) to give the form time to render.
  b) Check the page state:
     - If the form "Applicant Information - Tourist - Individual" is now visible → proceed to fill it. Do NOT click the link again.
     - If the page is still blank → call wait(seconds=3) once more, then check again.
     - If still blank after the second wait → only then call go_back and retry: check which page you land on:
         * Selection page (Tourist ETA / Business ETA / Transit ETA sidebar) → click "Apply for an Individual" directly. Do NOT navigate to the URL.
         * Terms & Conditions page → accept the radio, then click "Apply for an Individual".
  c) NEVER navigate to https://eta.gov.lk/etaslvisa/etaNavServ during retries — this causes an infinite loop.
  d) Once the form is visible, start filling it immediately and do NOT click "Apply for an Individual" again.

CLICK NEXT AFTER FILLING — IMPORTANT:
After all fields on the page are filled (Applicant Information, Travel Information, Contact Details, and Declaration sections complete), click the "Next" button at the bottom of the form to proceed to the next page. Do NOT click the final Submit/Pay button.

PASSPORT IMAGE — IMPORTANT:
The passport image is saved at: /home/user/autowser/uploads/passport.jpg
Use the `read_file` action to read this file. The model can see images — read the file and extract the following fields directly from the passport image:
  - SURNAME (family name / last name on passport)
  - OTHER_GIVEN_NAMES (given names / first + middle names on passport)
  - TITLE (derive from gender: Male → Mr, Female → Ms/Mrs)
  - DATE_OF_BIRTH (convert to MM/DD/YYYY format)
  - RE_ENTER_DATE_OF_BIRTH (same as DATE_OF_BIRTH)
  - GENDER (from passport)
  - NATIONALITY (country of nationality on passport)
  - COUNTRY_OR_REGION_OF_BIRTH (country of birth on passport)
  - PASSPORT_NUMBER (document number on passport)
  - RE_ENTER_PASSPORT_NUMBER (same as PASSPORT_NUMBER)
  - PASSPORT_ISSUED_DATE (date of issue, convert to MM/DD/YYYY)
  - PASSPORT_EXPIRY_DATE (date of expiry, convert to MM/DD/YYYY)
Do NOT ask for confirmation — read the file and use the extracted values directly.

DATE FORMAT — IMPORTANT:
The Sri Lanka ETA form uses MM/DD/YYYY format (month first, then day, then year).
Do NOT use DD/MM/YYYY.
Examples:
  - Date of Birth 14 March 1993   →  03/14/1993
  - Passport Issued 8 Nov 2019    →  11/08/2019
  - Passport Expiry 7 Nov 2029    →  11/07/2029
  - Arrival 20 June 2026          →  06/20/2026

DATE FIELDS — USE JAVASCRIPT EVALUATE ONLY — DO NOT USE input action:
Typing into date fields triggers a calendar popup that blocks the value from being set. Always use JavaScript evaluate for ALL date fields. Never use the input action for dates.

DATE FIELD HELPER FUNCTION — use this pattern for EVERY date field:
  function sd(el, v) {
    el.value = v;
    el.dispatchEvent(new Event('input', {bubbles:true}));
    el.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}));
    el.dispatchEvent(new KeyboardEvent('keyup', {key:'Escape', bubbles:true}));
    el.value = v;  // re-set after Escape in case calendar widget reset it
    el.dispatchEvent(new Event('change', {bubbles:true}));
    el.dispatchEvent(new Event('blur', {bubbles:true}));
  }
The `input` event registers the value with the calendar widget's internal state.
The `Escape` keydown+keyup closes the calendar popup. The value is set AGAIN after Escape in case the calendar widget reset it on close.
The `change` and `blur` finalize the value. DO NOT skip any of these events.

For Date of Birth and Re-Enter Date of Birth (set both together in ONE evaluate call):
  evaluate: (function(){ var _f='bdate+reenteredbdate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));} sd(document.getElementById('bdate'),'MM/DD/YYYY'); sd(document.getElementById('reenteredbdate'),'MM/DD/YYYY'); return 'bdate='+document.getElementById('bdate').value+' re='+document.getElementById('reenteredbdate').value; })()

For Passport Issued Date AND Passport Expiry Date (set BOTH together in ONE evaluate call — never separate):
  evaluate: (function(){ var _f='pidate+pedate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));} sd(document.getElementById('pidate'),'ISSUED_MM/DD/YYYY'); sd(document.getElementById('pedate'),'EXPIRY_MM/DD/YYYY'); return 'pidate='+document.getElementById('pidate').value+' pedate='+document.getElementById('pedate').value; })()

For Intended Arrival Date (field id=iadate):
  evaluate: (function(){ var _f='iadate'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));} sd(document.getElementById('iadate'),'MM/DD/YYYY'); return 'iadate='+document.getElementById('iadate').value; })()

VERIFY the evaluate return value contains the actual date you set (e.g. 'bdate=07/01/2000 re=07/01/2000'). If the returned value shows empty strings (e.g. 'bdate= re='), the calendar widget reset the value — in that case, immediately re-run the same evaluate call once more to re-apply.
Do NOT also type into the field after a successful evaluate.

AFTER CLICKING NEXT — IF PAGE DOES NOT ADVANCE:
Step 1 — Check ALL date field values immediately (do this first, before looking for errors):
  evaluate: (function(){ var ids=['bdate','reenteredbdate','pidate','pedate','iadate']; var r={}; ids.forEach(function(id){var el=document.getElementById(id); r[id]=el?el.value:'missing';}); return JSON.stringify(r); })()
  If ANY date field is empty or missing, re-run its date evaluate call (from above) to re-set it, then click Next again.

Step 2 — Check for visible validation errors (red borders, error classes):
  evaluate: (function(){ var errs=[]; document.querySelectorAll('input,select,textarea').forEach(function(el){ var s=window.getComputedStyle(el); if(s.borderColor.indexOf('255, 0')>=0||s.borderColor.indexOf('rgb(255,0')>=0||el.classList.contains('error')||el.classList.contains('invalid')){ errs.push(el.id||el.name); } }); return JSON.stringify(errs)||'no visible errors'; })()

Step 3 — Check for hidden validation error messages in the DOM:
  evaluate: (function(){ var msgs=[]; document.querySelectorAll('span,div,p,label').forEach(function(el){ var t=(el.innerText||el.textContent||'').trim(); if(t&&t.length<200&&(t.toLowerCase().includes('required')||t.toLowerCase().includes('invalid')||t.toLowerCase().includes('please'))&&el.children.length===0){ msgs.push({id:el.id,cls:el.className,text:t,vis:window.getComputedStyle(el).display}); } }); return JSON.stringify(msgs.slice(0,15)); })()

Fix any empty date fields or flagged fields, then click Next again.

DROPDOWN VALUES ARE ALL CAPS — IMPORTANT:
All country and nationality dropdowns on this form use ALL CAPS values (e.g. `INDIA`, not `India`). Always use the ALL CAPS version when selecting from dropdowns.

CLEAR FIELDS BEFORE TYPING — IMPORTANT:
If any field already has a default or pre-filled value, clear it before typing:
  1. Click the field to focus it.
  2. Press Ctrl+A to select all, then Backspace to delete.
  3. Confirm the field is empty, then type the new value in one go.

SKIP FIELDS THAT DON'T NEED CHANGES — IMPORTANT:
  - Optional field with no value supplied below → skip entirely.
  - Field already showing the correct value → leave it, do not re-interact.
  - Only interact when current value ≠ required value, or field is required and empty.

CHILD INFORMATION — IMPORTANT:
The form has a "Child information in parent's passport" section with an Enable checkbox.
Leave it unchecked — there are no accompanying children.

DO NOT STOP FOR EMPTY OPTIONAL FIELDS — IMPORTANT:
Any key below that is absent or blank is an explicit "leave blank" instruction.
Never stop with WAITING_FOR_USER because a field is empty or optional.
Only stop for site-level blockers (CAPTCHA, login wall, site error).

SKIP-AND-REVISIT ON REPEATED FAILURE — IMPORTANT:
If a field fails twice in a row, skip it, finish all other fields, then return.
Call WAITING_FOR_USER only if a required field still fails after the second pass.

# ── APPLICANT INFORMATION ───────────────────────────────────────────
# Read from passport image:
SURNAME=<from passport>
OTHER_GIVEN_NAMES=<from passport>
TITLE=<derive from gender on passport>
DATE_OF_BIRTH=<from passport, MM/DD/YYYY>
RE_ENTER_DATE_OF_BIRTH=<same as DATE_OF_BIRTH>
GENDER=<from passport>
NATIONALITY=<from passport — use INDIA (not INDIAN). If passport says "INDIAN", use "INDIA" for the dropdown.>
COUNTRY_OR_REGION_OF_BIRTH=<from passport — convert to ALL CAPS, e.g. INDIA>
PASSPORT_NUMBER=<from passport>
RE_ENTER_PASSPORT_NUMBER=<same as PASSPORT_NUMBER>
PASSPORT_ISSUED_DATE=<from passport, MM/DD/YYYY>
PASSPORT_EXPIRY_DATE=<from passport, MM/DD/YYYY>

PASSPORT NUMBER + RE-ENTER — USE EVALUATE — IMPORTANT:
The Passport Number field and Re Enter Passport Number field must BOTH be set together via one evaluate call.
Do NOT use the `input` action for either — the values do not stick.
Use this evaluate (replace PVAL with the actual passport number):
  evaluate: (function(){ var _tag='passportfields'; var pval='PVAL'; var inputs=Array.from(document.querySelectorAll('input[type="text"],input:not([type])')); var pi=inputs.findIndex(function(el){return el.id&&el.id.toLowerCase().includes('passport')&&!el.id.toLowerCase().includes('re')&&!el.id.toLowerCase().includes('date');}); if(pi<0) return 'passport field not found'; var pf=inputs[pi]; var re=inputs[pi+1]; pf.value=pval; pf.dispatchEvent(new Event('input',{bubbles:true})); pf.dispatchEvent(new Event('change',{bubbles:true})); if(re){re.value=pval; re.dispatchEvent(new Event('input',{bubbles:true})); re.dispatchEvent(new Event('change',{bubbles:true}));} return 'pno='+pf.id+':'+pf.value+' re='+( re?re.id+':'+re.value:'none'); })()
If the result shows both passport IDs with the correct value, both fields are filled correctly.
# Optional — provide if known, otherwise leave blank:
OCCUPATION=

# ── TRAVEL INFORMATION ──────────────────────────────────────────────
WHERE_YOU_HAVE_BEEN_LAST_14_DAYS=INDIA
VISA_REQUIRED_DAYS=30  ← use JavaScript evaluate to set this: document.getElementById('RequestedVisaDays').value='30'; then dispatch change event. Do NOT use select_dropdown for this field — it will be reverted by the page framework.
INTENDED_ARRIVAL_DATE=06/20/2026
PURPOSE_OF_VISIT=Sightseeing or Holidaying
PORT_OF_DEPARTURE=Kolkata
AIRLINE_VESSEL=IndiGo
FLIGHT_VESSEL_NUMBER=

# ── CONTACT DETAILS ─────────────────────────────────────────────────
ADDRESS_LINE1=12B Ballygunge Place
ADDRESS_LINE2=Kolkata, West Bengal 700019
CITY=Kolkata
STATE=West Bengal
ZIP_POSTAL_CODE=700019
COUNTRY_OR_REGION=INDIA
ADDRESS_IN_SRI_LANKA=Cinnamon Grand Colombo, 77 Galle Road, Colombo 00300
EMAIL_ADDRESS=anirudh.sharma93@gmail.com
RE_ENTER_EMAIL_ADDRESS=anirudh.sharma93@gmail.com
TELEPHONE_NUMBER=+919830000000
MOBILE_NUMBER=
FAX_NUMBER=

# ── DECLARATION ─────────────────────────────────────────────────────
HAS_VALID_RESIDENCE_VISA_TO_SRI_LANKA=No
CURRENTLY_IN_SRI_LANKA_WITH_VALID_ETA=No
HAS_MULTIPLE_ENTRY_VISA_TO_SRI_LANKA=No
CONFIRM_INFORMATION_IS_CORRECT=true


## Structured Data

### Applicant Information
- `SURNAME`: read from uploaded passport image
- `OTHER_GIVEN_NAMES`: read from uploaded passport image
- `TITLE`: derive from gender on passport (Male → Mr, Female → Ms)
- `DATE_OF_BIRTH`: read from passport, convert to MM/DD/YYYY
- `RE_ENTER_DATE_OF_BIRTH`: same as DATE_OF_BIRTH
- `GENDER`: read from uploaded passport image
- `NATIONALITY`: read from passport, convert to ALL CAPS (e.g. `INDIA`)
- `COUNTRY_OR_REGION_OF_BIRTH`: read from passport, convert to ALL CAPS (e.g. `INDIA`)
- `OCCUPATION`: _(optional — leave blank if not provided)_
- `PASSPORT_NUMBER`: read from uploaded passport image
- `RE_ENTER_PASSPORT_NUMBER`: same as PASSPORT_NUMBER _(use the evaluate approach described above — do NOT use input action, the field ID is not reenteredpassportno)_
- `PASSPORT_ISSUED_DATE`: read from passport, convert to MM/DD/YYYY
- `PASSPORT_EXPIRY_DATE`: read from passport, convert to MM/DD/YYYY

### Travel Information
- `WHERE_YOU_HAVE_BEEN_LAST_14_DAYS`: `INDIA` _(departure country dropdown — use exact value INDIA in ALL CAPS)_
- `VISA_REQUIRED_DAYS`: `30` _(select 30 days from dropdown)_
- `INTENDED_ARRIVAL_DATE`: `06/20/2026` ← MM/DD/YYYY
- `PURPOSE_OF_VISIT`: `Sightseeing or Holidaying`
- `PORT_OF_DEPARTURE`: `Kolkata` _(text field)_
- `AIRLINE_VESSEL`: `IndiGo` _(optional)_
- `FLIGHT_VESSEL_NUMBER`: _(leave blank)_

### Contact Details
- `ADDRESS_LINE1`: `12B Ballygunge Place`
- `ADDRESS_LINE2`: `Kolkata, West Bengal 700019` _(optional)_
- `CITY`: `Kolkata`
- `STATE`: `West Bengal`
- `ZIP_POSTAL_CODE`: `700019` _(optional)_
- `COUNTRY_OR_REGION`: `INDIA` _(use exact value INDIA in ALL CAPS)_
- `ADDRESS_IN_SRI_LANKA`: `Cinnamon Grand Colombo, 77 Galle Road, Colombo 00300` _(max 90 chars)_
- `EMAIL_ADDRESS`: `anirudh.sharma93@gmail.com`
- `RE_ENTER_EMAIL_ADDRESS`: `anirudh.sharma93@gmail.com`
- `TELEPHONE_NUMBER`: `+919830000000`
- `MOBILE_NUMBER`: _(leave blank)_
- `FAX_NUMBER`: _(leave blank)_

### Declaration
- `HAS_VALID_RESIDENCE_VISA_TO_SRI_LANKA`: `No`
- `CURRENTLY_IN_SRI_LANKA_WITH_VALID_ETA`: `No`
- `HAS_MULTIPLE_ENTRY_VISA_TO_SRI_LANKA`: `No`
- `CONFIRM_INFORMATION_IS_CORRECT`: `true` ← tick the checkbox
