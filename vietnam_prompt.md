goto https://evisa.gov.vn/e-visa/foreigners and navigate to the application page.
clicking on the apply button will open the actual form in a separate tab.
fill the form, stop at the review application page.

NAVIGATION — IMPORTANT:
The eVisa entry page does NOT take you straight to the form. Follow this exact sequence:
  1. Open https://evisa.gov.vn/e-visa/foreigners. A "DECLARATION INSTRUCTIONS" modal
     appears almost immediately. Do NOT click any "Apply", "e-Visa", or menu items
     yet — they are not what opens the form.
  2. Scroll inside the declaration modal all the way to the bottom. Two checkboxes
     are at the end of the declaration text:
       - one for "Confirmation of compliance with Vietnamese laws"
       - one for "Confirmation of reading the instructions"
     Click BOTH checkboxes. They are the prerequisites that enable the "Next" button
     at the bottom of the modal.
  3. Once both checkboxes are ticked, the "Next" button becomes enabled. Click it.
     That click is what opens the actual application form (often in a new tab — switch
     to the new tab if one opens, otherwise stay on the same tab).
  4. APPLICATION FORM RECOGNITION: after clicking the modal's Next button, the
     site may show the form at `https://evisa.gov.vn/` (root URL) rather than
     `/e-visa/foreigners`. If the visible page shows the red
     `VIET NAM E-VISA APPLICATION FORM` header and the three-step stepper
     (`Fill out the Application form`, `Review application form`, `Payment`),
     you ARE on the correct form page. Do NOT navigate back to
     `/e-visa/foreigners` and do NOT repeat the declaration modal. The area
     below the stepper may look blank for a few seconds while the first form
     section finishes rendering — wait briefly or scroll/Tab down to reach the
     first fields.
  5. Only AFTER the form is visible should you begin filling fields. Fill only the
     mandatory fields (those marked with an asterisk *) and any non-mandatory field
     whose current value does NOT already match the user data. Per the SKIP rule
     below, leave optional fields with no user data and pre-filled fields with the
     correct value untouched.

CLEAR FIELDS BEFORE TYPING — IMPORTANT:
Many fields in this form arrive with a default value (e.g. the Date of Birth field
shows `01/08/2000` by default). If you type a new value without first clearing the
field, the keystrokes get inserted/appended into the existing text and you end up
with garbled values like `01/08/2000/1993` instead of the intended `14/03/1993`.

Before typing into ANY field that already has a value (default or otherwise):
  1. Click into the field to focus it.
  2. Select all of its content (Ctrl+A) and delete it (Backspace or Delete), OR use
     the field's own clear button if one is visible.
  3. Confirm the field is empty before typing.
  4. Then type the new value as a single literal string.
After typing, press Tab or click outside the field and verify the visible value
matches what you intended. If it does not, clear and re-type once — never try
to "edit" the partial value in place.

DATE FIELDS — IMPORTANT:
For every date field (Date of Birth, Passport Issue Date, Passport Expiry Date,
Intended Date of Entry, etc.), DO NOT open or navigate the calendar / date-picker
widget. Instead, click directly into the field's text input (placeholder usually
shows `DD/MM/YYYY`) and type the date value as a literal string in `DD/MM/YYYY`
format. After typing, press Tab or click outside the field to commit the value.
If the field doesn't accept the typed value on first try, click into it once more
and re-type — do NOT fall back to the calendar UI under any circumstances.
If a calendar overlay appears after you type (some date fields auto-open it), IGNORE
the overlay. Do NOT click any element inside the calendar, do NOT click a "home" /
"today" / back-to-current-date button, and do NOT try to dismiss it by clicking
elsewhere on the form just to close it. Move on to the next field — the typed
value is already committed; the overlay will close on its own when focus shifts.

FILE UPLOADS — IMPORTANT:
For every file-upload field (PORTRAIT_PHOTO, PASSPORT_DATA_PAGE_IMAGE, any other
document), upload by injection only — call `upload_file` with the staged file
path. Do NOT click any "Choose file", "Browse", "Select file", or "Upload from
device" button — those open the native OS file picker and break the injection.
The `index` you pass to `upload_file` is a browser-state interactive index
(`[N]` in the page summary); it does NOT need to point at the `<input type="file">`
itself. Pass the index of any visible nearby interactive element (the upload
card, label, row, or section header) — browser-use walks up the DOM to find the
real `<input type="file">` and injects there.
The `index` value printed inside `find_elements(...)` results is just its own
positional offset; it is NOT a browser-state interactive index and must not be
passed to `upload_file`. Treat any specific index seen in earlier runs or
examples as stale — always pick the index from the CURRENT interactive list.
If no upload-related element appears in the interactive list, prefer the
`evaluate` action (DOM.evaluate) to inspect the upload area's DOM — return the
file input's id, parent chain, and nearby labelled element so you can pick a
matching interactive index, then retry `upload_file`. If the section is closed,
the minimal page-controlled reveal (click a document row/card/tab that does not
open the native picker) is allowed; after revealing, re-read the interactive
list and retry. Only stop with `WAITING_FOR_USER` once evaluate-based discovery,
a reveal interaction, and at least two distinct nearby indices have all failed —
or when the site returns an explicit rejection message after a successful
injection.
TRUST the tool result. When `upload_file` returns "Successfully uploaded file to
index N", the file is on the input — DOM.setFileInputFiles is synchronous.
The eVisa form takes a couple of seconds to render the uploaded filename and
thumbnail in the upload card; the screenshot you see immediately after the tool
call may still show "Choose file"/placeholder text. Do NOT issue a second
`upload_file` for the same slot just because vision did not confirm — wait one
step or move on to the next field, then re-check.

PAGE LOAD PATIENCE — IMPORTANT:
The Vietnam eVisa application form can take a while to fully render after
navigation. If the page looks mostly blank/white, shows only a skeleton, or the
form fields aren't visible yet, wait 30 seconds for the form to render. If the
page is still blank after 30 seconds, reload the page.

SKIP FIELDS THAT DON'T NEED CHANGES — IMPORTANT:
For every field on the form, decide if you need to act on it before doing anything:
  - If a field is OPTIONAL (not marked required, no asterisk, no "Required" label)
    AND the user data above does NOT supply a value for that field's key, skip
    the field entirely. Do not click into it, do not type a placeholder value,
    do not "verify" it.
  - If a field is ALREADY pre-filled or pre-selected with the SAME value the
    user data above asks for (e.g. a radio button defaulted to the correct
    choice, a dropdown already showing the right country, a checkbox already
    in the desired state), leave it as-is. Do not re-click it, do not re-type
    the same value, do not "confirm" it.
  - Only interact with a field when the current state does NOT match the user
    data, or when the field is required AND empty.
This prevents wasted steps and avoids accidentally toggling correct state into
incorrect state (e.g. unchecking a checkbox that was already correctly checked).

TRIP DROPDOWNS — IMPORTANT:
The trip section contains mandatory dropdown/select fields that must show an
accepted visible selection before the form can proceed. Do NOT treat opening a
dropdown or typing into a hidden search input as completion. After each
dropdown selection, verify the visible selected value in the field shell.

For each searchable dropdown:
  1. Click the dropdown field to open it.
  2. Type a short search query (e.g. `Pham Ngu Lao`, `Ngu Lao`, or `Tan Son Nhat`,
     `Tan Son`) into the field's search input.
  3. Wait for the option list to render, then CLICK the matching option (not
     just press Enter — clicking the option is more reliable).
  4. Confirm the field's visible label now shows the selected value.

Specific dropdowns to verify:
  - PROVINCE_CITY must read `Ho Chi Minh City` or the site's equivalent
    `HO CHI MINH City`.
  - WARD_COMMUNE must read `Pham Ngu Lao`. Do NOT leave or select
    `BEN CAT WARD` — that is the wrong ward.
  - INTENDED_BORDER_GATE_OF_ENTRY must read `Tan Son Nhat International Airport`.
  - INTENDED_BORDER_GATE_OF_EXIT must read `Tan Son Nhat International Airport`.

If the option list does not show the intended value, try a shorter search
(e.g. `Ngu Lao`, `Tan Son`, `TSN`) before giving up. Never settle for a nearby
or alphabetically adjacent option.

EMPTY OPTIONAL VALUES ARE NOT MISSING — IMPORTANT:
A user-supplied value of an empty string (e.g. `PHONE_NUMBER_IN_Vietnam=`) is a
DEFINITIVE instruction to leave that field blank — it is NOT a missing value, and
it is NOT a reason to stop with WAITING_FOR_USER. Skip the field per the SKIP rule
above and continue filling the rest of the form. If the site later rejects the
empty field with an inline error or refuses to advance past the current page,
report that specific site error in WAITING_FOR_USER — never stop just because a
field is empty by user instruction.

DO NOT WAITING_FOR_USER FOR FIELDS — IMPORTANT:
Never stop with WAITING_FOR_USER about a form field's value being empty,
blank, missing, optional, or unknown. The user data above is complete: any key
that is absent or set to empty is an explicit "leave blank" instruction. Fill
what is provided, skip what is empty/absent, and proceed to the next field.
Only stop with WAITING_FOR_USER for site-level problems (CAPTCHA, login wall,
inaccessible iframe, the site itself returning an error after you submitted
the current value), never for field-value problems.

SKIP-AND-REVISIT ON REPEATED FAILURE — IMPORTANT:
If you fail to fill or interact with a field TWICE in a row (two consecutive
`Verdict: Failure` outcomes on the same field), STOP working on that field and
move on to the next one in the prompt. Maintain a mental list of skipped fields.
After completing every other field on the form, return to the skipped list and
attempt each once more. Only call `WAITING_FOR_USER` if a field is still failing
after this second pass AND it is required. Do not spend more than 3 total
attempts on any single field across the whole run.

# ── FOREIGNER'S IMAGES ──────────────────────────────────────────────
PORTRAIT_PHOTO=/home/user/Downloads/photo.png
PASSPORT_DATA_PAGE_IMAGE=/home/user/Downloads/passport.jpg

# ── PERSONAL INFORMATION ────────────────────────────────────────────
SURNAME=Sharma
MIDDLE_AND_GIVEN_NAME=Anirudh Kumar
DATE_OF_BIRTH_TYPE=full
DATE_OF_BIRTH_VALUE=14/03/1993
SEX=male
NATIONALITY=India
IDENTITY_CARD=XXXXXXX
EMAIL=anirudh.sharma93@gmail.com
RE_ENTER_EMAIL=anirudh.sharma93@gmail.com
AGREE_TO_CREATE_ACCOUNT_BY_EMAIL=true
RELIGION=Hindu
PLACE_OF_BIRTH=Kolkata, West Bengal, India
OTHER_PASSPORT_USED_FOR_Vietnam_ENTRY=no
MULTIPLE_NATIONALITIES=no
VIOLATION_OF_VietnamESE_LAWS=no

# ── REQUESTED INFORMATION ───────────────────────────────────────────
VISA_ENTRY_TYPE=single_entry
VISA_VALID_FROM=20/06/2026
VISA_VALID_TO=04/07/2026

# ── PASSPORT INFORMATION ────────────────────────────────────────────
PASSPORT_NUMBER=N3847291
PASSPORT_TYPE=ordinary
PASSPORT_DATE_OF_ISSUE=08/11/2019
PASSPORT_EXPIRY_DATE=07/11/2029
HOLDS_OTHER_VALID_PASSPORT=no

# ── CONTACT INFORMATION ─────────────────────────────────────────────
PERMANENT_RESIDENTIAL_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
CONTACT_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
TELEPHONE_NUMBER=+919830XXXXXX
EMERGENCY_CONTACT_FULL_NAME=Meera Sharma
EMERGENCY_CONTACT_RESIDENTIAL_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
EMERGENCY_CONTACT_TELEPHONE_NUMBER=+919831XXXXXX
EMERGENCY_CONTACT_RELATIONSHIP=Mother

# ── OCCUPATION ──────────────────────────────────────────────────────
OCCUPATION=Software Engineer
# OCCUPATION_INFO, POSITION_COURSE_OF_STUDY, and Company/agency/school NAME/
# ADDRESS/PHONE are optional in the Vietnam form and intentionally not supplied.
# The SKIP rule above must leave them blank.

# ── TRIP INFORMATION ────────────────────────────────────────────────
PURPOSE_OF_ENTRY=tourism
INTENDED_DATE_OF_ENTRY=20/06/2026
INTENDED_LENGTH_OF_STAY=15
PHONE_NUMBER_IN_Vietnam=
RESIDENTIAL_ADDRESS_IN_Vietnam=152 Bui Vien Street, Pham Ngu Lao Ward
PROVINCE_CITY=Ho Chi Minh City
WARD_COMMUNE=Pham Ngu Lao
INTENDED_BORDER_GATE_OF_ENTRY=Tan Son Nhat International Airport
INTENDED_BORDER_GATE_OF_EXIT=Tan Son Nhat International Airport
COMMITTED_TO_DECLARE_TEMPORARY_RESIDENCE=true
HAS_AGENCY_ORGANIZATION_CONTACT_IN_Vietnam=no
VISITED_Vietnam_LAST_YEAR=no
HAS_RELATIVES_IN_Vietnam=no

# ── ACCOMPANYING CHILDREN ───────────────────────────────────────────
# None

# ── TRIP EXPENSES & INSURANCE ───────────────────────────────────────
INTENDED_EXPENSES_USD=1200
DID_BUY_INSURANCE=yes
EXPENSE_COVERED_BY=self

# ── FORM FOOTER ─────────────────────────────────────────────────────
CONFIRM_COMPLIANCE_WITH_VietnamESE_LAWS=true
CONFIRM_INSTRUCTIONS_READ_AND_COMPLETED=true


## Structured Data

### Foreigner's Images
- `PORTRAIT_PHOTO`: `/home/user/Downloads/photo.png`
- `PASSPORT_DATA_PAGE_IMAGE`: `/home/user/Downloads/passport.jpg`

### Personal Information
- `SURNAME`: `Sharma`
- `MIDDLE_AND_GIVEN_NAME`: `Anirudh Kumar`
- `DATE_OF_BIRTH_TYPE`: `full`
- `DATE_OF_BIRTH_VALUE`: `14/03/1993`
- `SEX`: `male`
- `NATIONALITY`: `India`
- `IDENTITY_CARD`: `XXXXXXX`
- `EMAIL`: `anirudh.sharma93@gmail.com`
- `RE_ENTER_EMAIL`: `anirudh.sharma93@gmail.com`
- `AGREE_TO_CREATE_ACCOUNT_BY_EMAIL`: `true`
- `RELIGION`: `Hindu`
- `PLACE_OF_BIRTH`: `Kolkata, West Bengal, India`
- `OTHER_PASSPORT_USED_FOR_Vietnam_ENTRY`: `no`
- `MULTIPLE_NATIONALITIES`: `no`
- `VIOLATION_OF_VietnamESE_LAWS`: `no`

### Requested Information
- `VISA_ENTRY_TYPE`: `single_entry`
- `VISA_VALID_FROM`: `20/06/2026`
- `VISA_VALID_TO`: `04/07/2026`

### Passport Information
- `PASSPORT_NUMBER`: `N3847291`
- `PASSPORT_TYPE`: `ordinary`
- `PASSPORT_DATE_OF_ISSUE`: `08/11/2019`
- `PASSPORT_EXPIRY_DATE`: `07/11/2029`
- `HOLDS_OTHER_VALID_PASSPORT`: `no`

### Contact Information
- `PERMANENT_RESIDENTIAL_ADDRESS`: `12B Ballygunge Place, Kolkata, West Bengal 700019`
- `CONTACT_ADDRESS`: `12B Ballygunge Place, Kolkata, West Bengal 700019`
- `TELEPHONE_NUMBER`: `+919830XXXXXX`
- `EMERGENCY_CONTACT_FULL_NAME`: `Meera Sharma`
- `EMERGENCY_CONTACT_RESIDENTIAL_ADDRESS`: `12B Ballygunge Place, Kolkata, West Bengal 700019`
- `EMERGENCY_CONTACT_TELEPHONE_NUMBER`: `+919831XXXXXX`
- `EMERGENCY_CONTACT_RELATIONSHIP`: `Mother`

### Occupation
- `OCCUPATION`: `Software Engineer`
- _OCCUPATION_INFO, POSITION_COURSE_OF_STUDY, and Company/agency/school NAME, ADDRESS, PHONE are optional — leave blank._

### Trip Information
- `PURPOSE_OF_ENTRY`: `tourism`
- `INTENDED_DATE_OF_ENTRY`: `20/06/2026`
- `INTENDED_LENGTH_OF_STAY`: `15`
- `PHONE_NUMBER_IN_Vietnam`: ``
- `RESIDENTIAL_ADDRESS_IN_Vietnam`: `152 Bui Vien Street, Pham Ngu Lao Ward`
- `PROVINCE_CITY`: `Ho Chi Minh City`
- `WARD_COMMUNE`: `Pham Ngu Lao`
- `INTENDED_BORDER_GATE_OF_ENTRY`: `Tan Son Nhat International Airport`
- `INTENDED_BORDER_GATE_OF_EXIT`: `Tan Son Nhat International Airport`
- `COMMITTED_TO_DECLARE_TEMPORARY_RESIDENCE`: `true`
- `HAS_AGENCY_ORGANIZATION_CONTACT_IN_Vietnam`: `no`
- `VISITED_Vietnam_LAST_YEAR`: `no`
- `HAS_RELATIVES_IN_Vietnam`: `no`

### Accompanying Children
- None

### Trip Expenses & Insurance
- `INTENDED_EXPENSES_USD`: `1200`
- `DID_BUY_INSURANCE`: `yes`
- `EXPENSE_COVERED_BY`: `self`

### Form Footer
- `CONFIRM_COMPLIANCE_WITH_VietnamESE_LAWS`: `true`
- `CONFIRM_INSTRUCTIONS_READ_AND_COMPLETED`: `true`
