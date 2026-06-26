NAVIGATION — IMPORTANT:

FIRST — CHECK IF THE FORM IS ALREADY OPEN:
Before doing any navigation, look at the current page.
If you can already see form input fields (surname, passport number, dropdowns, etc.),
the form is already open. In that case SKIP ALL navigation steps below and go
straight to filling the fields.

If the form is NOT yet open, follow these steps:
Step 1 — Navigate to: https://evisa.gov.vn/e-visa/foreigners

BLANK PAGE: After any navigation click that should load the form, call wait(seconds=3).
If the page is still blank after waiting, wait 3 more seconds — do NOT re-navigate.
The page will load. Only re-navigate if the blank persists after 2 waits.

Note: Starts directly on the application form page.

DATE FORMAT — IMPORTANT:
This form uses DD/MM/YYYY format (month first, then day, then year).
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
  - PASSPORT_ISSUE_DATE
  - PASSPORT_EXPIRATION_DATE
  - SEX
  - PLACE_OF_BIRTH
Do NOT ask for confirmation — read the file and use the extracted values directly.

# ── PAGE 1 FIELDS ──────────────────────────────────────────────────

# Surname (Last name)
input: id=basic_ttcnHo, text=RATHORE, clear=True

# Middle and given name (First name)
input: id=basic_ttcnDemVaTen, text=ANIRUDH SINGH, clear=True

# DD/MM/YYYY
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_ttcnNgayThangNamSinhStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_ttcnNgayThangNamSinhStr'),'01/07/2000'); return 'basic_ttcnNgayThangNamSinhStr='+document.getElementById('basic_ttcnNgayThangNamSinhStr').value; })() 
# If return value shows empty ('basic_ttcnNgayThangNamSinhStr='), re-run the same evaluate once more.

# Nationality — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcnMaQt
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=uni
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Indian'
# RECOVERY — if no results appeared after typing 'uni':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Indian' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Indian':
#   Report exactly: FIELD_MISMATCH: basic_ttcnMaQt — value 'Indian' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Identity Card
input: id=basic_ttcnCccd, text=, clear=True

# Email
input: id=basic_ttcnEmail, text=anirudh.sharma93@gmail.com, clear=True

# Religion
input: id=basic_ttcnTonGiao, text=Hindu, clear=True

# Place of birth
input: id=basic_ttcnNoiSinh, text=Jodhpur, Rajasthan, clear=True

# Re-enter Email
input: id=basic_ttcnConfirmEmail, text=anirudh.sharma93@gmail.com, clear=True

# Grant e-Visa valid from
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_nddnTtdtTuNgayStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_nddnTtdtTuNgayStr'),'DD/MM/YYYY'); return 'basic_nddnTtdtTuNgayStr='+document.getElementById('basic_nddnTtdtTuNgayStr').value; })() 
# If return value shows empty ('basic_nddnTtdtTuNgayStr='), re-run the same evaluate once more.

# To
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_nddnTtdtDenNgayStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_nddnTtdtDenNgayStr'),'DD/MM/YYYY'); return 'basic_nddnTtdtDenNgayStr='+document.getElementById('basic_nddnTtdtDenNgayStr').value; })() 
# If return value shows empty ('basic_nddnTtdtDenNgayStr='), re-run the same evaluate once more.

# Passport
input: id=basic_hcSo, text=X6337086, clear=True

# Issuing Authority/Place of issue
input: id=basic_hcNoiCap, text=, clear=True

# Type — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_hcLoai
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=ordin
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: ''
# RECOVERY — if no results appeared after typing 'ordin':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of '' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches '':
#   Report exactly: FIELD_MISMATCH: basic_hcLoai — value '' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Date of issue
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_hcNgayCapStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_hcNgayCapStr'),'23/06/2023'); return 'basic_hcNgayCapStr='+document.getElementById('basic_hcNgayCapStr').value; })() 
# If return value shows empty ('basic_hcNgayCapStr='), re-run the same evaluate once more.

# Expiry date
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_hcGiaTriDenStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_hcGiaTriDenStr'),'22/06/2033'); return 'basic_hcGiaTriDenStr='+document.getElementById('basic_hcGiaTriDenStr').value; })() 
# If return value shows empty ('basic_hcGiaTriDenStr='), re-run the same evaluate once more.

# Permanent residential address (declare in case the domestic contact address is different from the current residence)
input: id=basic_ttllDcThuongTru, text=, clear=True

# Contact address
input: id=basic_ttllDcLienHe, text=1, Jain Colony, Paota B Road, Jodhpur, clear=True

# Telephone number
input: id=basic_ttllSdt, text=+919830000000, clear=True

# Full name
input: id=basic_ttllLlHoTen, text=, clear=True

# Current residential address
input: id=basic_ttllLlNoiOHienTai, text=, clear=True

# Telephone number
input: id=basic_ttllLlSdt, text=, clear=True

# Relationship
input: id=basic_ttllLlQuanHe, text=, clear=True

# Occupation Info
input: id=basic_nnNgheNghiepHienTai, text=, clear=True

# Name of Company/Agency/School
input: id=basic_nnTenCtyCq, text=, clear=True

# Position/Course of study
input: id=basic_nnChucVu, text=, clear=True

# Address of Company/Agency/School
input: id=basic_nnDiaChi, text=, clear=True

# Company/agency/school phone number
input: id=basic_nnSdt, text=, clear=True

# Purpose of entry — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdMucDich
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=touri
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Tourist'
# RECOVERY — if no results appeared after typing 'touri':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Tourist' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Tourist':
#   Report exactly: FIELD_MISMATCH: basic_ttcdMucDich — value 'Tourist' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Intended date of entry
# IMPORTANT: verify return value shows field filled
evaluate: (function(){ var _f='basic_ttcdThoiGianNcStr'; function sd(el,v){el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));el.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',bubbles:true}));el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));el.dispatchEvent(new Event('blur',{bubbles:true}));if(!el.__valPatched){var orig=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value');Object.defineProperty(el,'value',{get:function(){return orig.get.call(el);},set:function(nv){if((nv===''||nv===null||nv===undefined)&&el.__blockClear){el.__blockedClears=(el.__blockedClears||0)+1;return;}orig.set.call(el,nv);},configurable:true});el.__valPatched=true;el.__blockClear=true;}}sd(document.getElementById('basic_ttcdThoiGianNcStr'),'20/06/2026'); return 'basic_ttcdThoiGianNcStr='+document.getElementById('basic_ttcdThoiGianNcStr').value; })() 
# If return value shows empty ('basic_ttcdThoiGianNcStr='), re-run the same evaluate once more.

# Intended length of stay in Viet Nam
input: id=basic_ttcdSoNgayTamTru, text=15, clear=True

# Phone number (in Viet Nam)
input: id=basic_ttcdSdt, text=, clear=True

# Residential address in Viet Nam — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdDcTamTru
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: ''
# RECOVERY — if no results appeared after typing '':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of '' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches '':
#   Report exactly: FIELD_MISMATCH: basic_ttcdDcTamTru — value '' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Province/city — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdTinhTp
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=ho chi
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Ho Chi Minh City'
# RECOVERY — if no results appeared after typing 'ho chi':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Ho Chi Minh City' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Ho Chi Minh City':
#   Report exactly: FIELD_MISMATCH: basic_ttcdTinhTp — value 'Ho Chi Minh City' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Ward / commune — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdPhuongXa
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=ben t
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Pham Ngu Lao'
# RECOVERY — if no results appeared after typing 'ben t':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Pham Ngu Lao' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Pham Ngu Lao':
#   Report exactly: FIELD_MISMATCH: basic_ttcdPhuongXa — value 'Pham Ngu Lao' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Intended border gate of entry — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdNcCuaKhau
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=tan so
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Tan Son Nhat International Airport'
# RECOVERY — if no results appeared after typing 'tan so':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Tan Son Nhat International Airport' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Tan Son Nhat International Airport':
#   Report exactly: FIELD_MISMATCH: basic_ttcdNcCuaKhau — value 'Tan Son Nhat International Airport' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Intended border gate of exit — searchable dropdown
# Step 1: click to open the dropdown
click: selector=#basic_ttcdXcCuaKhau
# Step 2: type search text — if results appear, ArrowDown + Enter to select
send_keys: keys=tan so
send_keys: keys=ArrowDown
send_keys: keys=Return
# Step 3: verify the field shows the expected value: 'Tan Son Nhat International Airport'
# RECOVERY — if no results appeared after typing 'tan so':
#   Clear the field (Ctrl+A then Delete), then progressively shorten:
#   Try first 5 chars of 'Tan Son Nhat International Airport' → still nothing? try 3 chars → 2 chars → 1 char
#   Accept the first matching option that appears
# MISMATCH — if after all attempts no option matches 'Tan Son Nhat International Airport':
#   Report exactly: FIELD_MISMATCH: basic_ttcdXcCuaKhau — value 'Tan Son Nhat International Airport' not found.
#   Then read the visible options and ask the user which one to select.
#   Do NOT guess or pick a random option.
# NOTE: custom_search_dropdown

# Intended expenses (in USD)
input: id=basic_kpbhDuTinh, text=, clear=True

# Sex — Ant Design list dropdown (no search)
# Click the field, then click the target option text directly
click: selector=#basic_ttcnGioiTinh
# Wait for dropdown list to appear, then click the option
# Target option text: 'Male'
# Verify the field now shows: 'Male'
# Available options: Male, Female
# NOTE: custom_list_dropdown

# Occupation — Ant Design list dropdown (no search)
# Click the field, then click the target option text directly
click: selector=#basic_nnNgheNghiep
# Wait for dropdown list to appear, then click the option
# Target option text: ''
# Verify the field now shows: ''
# NOTE: custom_list_dropdown

# Did you buy insurance? — Ant Design list dropdown (no search)
# Click the field, then click the target option text directly
click: selector=#basic_kpbhMuaBaoHiem
# Wait for dropdown list to appear, then click the option
# Target option text: 'Yes'
# Verify the field now shows: 'Yes'
# Available options: Yes, No
# NOTE: custom_list_dropdown

# Who will cover the trip’s expenses of the applicant — Ant Design list dropdown (no search)
# Click the field, then click the target option text directly
click: selector=#basic_kpbhNguoiDamBao
# Wait for dropdown list to appear, then click the option
# Target option text: ''
# Verify the field now shows: ''
# NOTE: custom_list_dropdown



AFTER CLICKING NEXT — IF PAGE DOES NOT ADVANCE:
Step 1 — Check ALL date field values (do this first):
  evaluate: (function(){ var ids=['basic_ttcnNgayThangNamSinhStr', 'basic_nddnTtdtTuNgayStr', 'basic_nddnTtdtDenNgayStr', 'basic_hcNgayCapStr', 'basic_hcGiaTriDenStr', 'basic_ttcdThoiGianNcStr']; var r={}; ids.forEach(function(id){var el=document.getElementById(id); r[id]=el?el.value:'missing';}); return JSON.stringify(r); })()
  If ANY date field is empty, re-run its evaluate to re-set it, then click Next again.

Step 2 — Check for visible validation errors:
  evaluate: (function(){ var errs=[]; document.querySelectorAll('input,select,textarea').forEach(function(el){ var s=window.getComputedStyle(el); if(s.borderColor.indexOf('255, 0')>=0||el.classList.contains('error')||el.classList.contains('invalid')){ errs.push(el.id||el.name); } }); return JSON.stringify(errs)||'no visible errors'; })()

Step 3 — Check for hidden validation messages:
  evaluate: (function(){ var msgs=[]; document.querySelectorAll('span,div,p').forEach(function(el){ var t=(el.innerText||'').trim(); if(t&&t.length<200&&(t.toLowerCase().includes('required')||t.toLowerCase().includes('invalid'))&&el.children.length===0){ msgs.push({id:el.id,text:t,vis:window.getComputedStyle(el).display}); } }); return JSON.stringify(msgs.slice(0,10)); })()

Fix any empty or flagged fields, then click Next again.


## Structured Data


- `SURNAME`: `RATHORE` ← UPPERCASE

- `GIVEN_NAMES`: `ANIRUDH SINGH` ← UPPERCASE

- `DATE_OF_BIRTH`: `01/07/2000` ← DD/MM/YYYY

- `NATIONALITY`: `Indian` ← Title_Case

- `EMAIL_ADDRESS`: `anirudh.sharma93@gmail.com` ← email

- `RELIGION`: `Hindu` ← Title_Case

- `PLACE_OF_BIRTH`: `Jodhpur, Rajasthan` ← Title_Case

- `SEX`: `Male` ← Title_Case

- `PASSPORT_NUMBER`: `X6337086` ← ALPHANUMERIC

- `PASSPORT_ISSUE_DATE`: `23/06/2023` ← DD/MM/YYYY

- `PASSPORT_EXPIRATION_DATE`: `22/06/2033` ← DD/MM/YYYY

- `ADDRESS_LINE_1`: `1, Jain Colony, Paota B Road, Jodhpur` ← Street Address

- `PHONE_NUMBER`: `+919830000000` ← phone

- `PURPOSE_OF_ENTRY`: `Tourist` ← Title_Case

- `INTENDED_DATE_OF_ENTRY`: `20/06/2026` ← DD/MM/YYYY

- `LENGTH_OF_STAY`: `15` ← number

- `VIETNAM_PROVINCE_CITY`: `Ho Chi Minh City` ← Title_Case

- `VIETNAM_WARD_COMMUNE`: `Pham Ngu Lao` ← Title_Case

- `BORDER_GATE_OF_ENTRY`: `Tan Son Nhat International Airport` ← Title_Case

- `BORDER_GATE_OF_EXIT`: `Tan Son Nhat International Airport` ← Title_Case