goto https://evisa.gov.vn/e-visa/foreigners and navigate to the application page.
activating the apply/next flow will open the actual form in a separate tab.
fill the form, stop at the review application page.

FORM-FILLING KEYBOARD METHOD — IMPORTANT:
Use the keyboard-only method ONLY after the actual application form is visible.
Before the form is visible, use the most reliable normal page interaction to get
through the entry page and declaration modal, including clicking the declaration
checkboxes and Next button if needed.

Once the application form is visible, do not use mouse clicks, pointer movement,
coordinate clicks, or click actions for form navigation or field selection. Use
the keyboard to move focus and activate controls. The ONLY exception is the
`upload_file` tool (file injection) — it never simulates a click, never opens
the native picker, and remains the required way to attach files even while the
rest of the form is keyboard-driven.
  - Press Tab / Shift+Tab to move focus through fields, buttons, checkboxes,
    radio groups, upload inputs, and dropdowns.
  - Press Space to check or uncheck checkboxes and to select the focused radio
    button.
  - Press Enter only when activating the focused button or confirming a focused
    dropdown option is intended.
  - For dropdown/select fields, focus the control with Tab, open it with Enter or
    Space, then use ArrowDown / ArrowUp to move through options. Type the first
    few characters of the target option when helpful to narrow the list, then use
    arrows and Enter to confirm the correct option.
  - For date and text inputs, focus the input with Tab, use Ctrl+A then Backspace
    or Delete to clear any existing value, type the full final value once, and
    press Tab to commit and move onward.
  - If focus becomes lost or trapped while filling the application form, use
    Tab/Shift+Tab, Escape, or page-level keyboard shortcuts to recover focus.
    Do not fall back to mouse clicks on form fields.

NAVIGATION — IMPORTANT:
The eVisa entry page does NOT take you straight to the form. Follow this exact sequence:
  1. Open https://evisa.gov.vn/e-visa/foreigners. A "DECLARATION INSTRUCTIONS" modal
     appears almost immediately. Do NOT click any "Apply", "e-Visa", or menu items
     yet — they are not what opens the form.
  2. Scroll inside the declaration modal all the way to the bottom. Two checkboxes
     are at the end of the declaration text:
       - one for "Confirmation of compliance with Vietnamese laws"
       - one for "Confirmation of reading the instructions"
     Click BOTH checkboxes if that is the reliable way to select them. They are
     the prerequisites that enable the "Next" button at the bottom of the modal.
  3. Once both checkboxes are ticked, the "Next" button becomes enabled. Click it
     if needed. That activation opens the actual application form (often in a new
     tab — switch to the new tab if one opens, otherwise stay on the same tab).
  4. Only AFTER the form is visible should you begin filling fields. Fill only the
     mandatory fields (those marked with an asterisk *) and any non-mandatory field
     whose current value does NOT already match the user data. Per the SKIP rule
     below, leave optional fields with no user data and pre-filled fields with the
     correct value untouched. From this point onward, use the keyboard-only method
     for form field navigation and selection.

CLEAR FIELDS BEFORE TYPING — IMPORTANT:
Many fields in this form arrive with a default value (e.g. the Date of Birth field
shows `01/08/2000` by default). If you type a new value without first clearing the
field, the keystrokes get inserted/appended into the existing text and you end up
with garbled values like `01/08/2000/1993` instead of the intended `14/03/1993`.

Before typing into ANY field that already has a value (default or otherwise):
  1. Move focus into the field with Tab / Shift+Tab.
  2. Select all of its content (Ctrl+A) and delete it (Backspace or Delete), OR use
     the field's own clear button if one is visible.
  3. Confirm the field is empty before typing.
  4. Then type the new value as a single literal string.
After typing, press Tab to commit the field and verify the visible value
matches what you intended. If it does not, clear and re-type once — never try
to "edit" the partial value in place.

DATE FIELDS — IMPORTANT:
For every date field (Date of Birth, Passport Issue Date, Passport Expiry Date,
Intended Date of Entry, etc.), DO NOT open or navigate the calendar / date-picker
widget. Instead, focus the field's text input with Tab (placeholder usually
shows `DD/MM/YYYY`) and type the date value as a literal string in `DD/MM/YYYY`
format. After typing, press Tab to commit the value.
If the field doesn't accept the typed value on first try, focus it once more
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
device" button (with mouse OR by Tab+Enter via keyboard) — activating those
opens the native OS file picker and breaks the injection.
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
keyboard-focus a reveal control that is NOT a file-picker button (a section
header, a document-type tab) and press Enter/Space to open it; re-read the
interactive list and retry `upload_file`. Only stop with `WAITING_FOR_USER`
once evaluate-based discovery, a reveal interaction, and at least two distinct
nearby indices have all failed — or when the site returns an explicit rejection
message after a successful injection.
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
    the field entirely. Tab past it without modifying — do not type, do not
    select, do not "verify" it.
  - If a field is ALREADY pre-filled or pre-selected with the SAME value the
    user data above asks for (e.g. a radio button defaulted to the correct
    choice, a dropdown already showing the right country, a checkbox already
    in the desired state), leave it as-is. Tab past it without modifying —
    do not re-select, re-type, or "confirm" it.
  - Only interact with a field when the current state does NOT match the user
    data, or when the field is required AND empty.
This prevents wasted steps and avoids accidentally toggling correct state into
incorrect state (e.g. unchecking a checkbox that was already correctly checked).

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
