Go to https://evisa.gov.vn/e-visa/foreigners and navigate to the actual
application form. Fill the form, then on the review application page solve the
CAPTCHA and press Next. On the Payment page, check the "I agree to pay"
checkbox and stop once the credit card details page appears.

The declaration "Next" flow may open the application form in a separate tab. If
a new tab opens, switch to it; otherwise continue in the same tab.

FORM-FILLING KEYBOARD METHOD - IMPORTANT:
Use keyboard interaction as much as possible throughout the whole task. Before
the actual application form is visible, prefer keyboard navigation and keyboard
activation when it is reliable: Tab / Shift+Tab to move focus, Space for
checkboxes, Enter for focused buttons, and arrow keys for scrollable or
selectable controls. Use normal mouse/page interaction before the form only when
keyboard interaction is unreliable or would waste steps, such as when scrolling
inside the declaration modal or selecting the declaration checkboxes and Next
button.

Once the application form is visible, do not                                                                                                                                                                                               use mouse clicks, pointer movement,
coordinate clicks, or click actions for form navigation or field selection. Use
the keyboard to move focus and activate controls. The only post-form exception
is the `upload_file` tool for file injection. It does not simulate a click, does
not open the native file picker, and remains the required way to attach files
while the rest of the form is keyboard-driven.

- Press Tab / Shift+Tab to move focus through fields, buttons, checkboxes,
  radio groups, upload inputs, dropdowns, section headers, and tabs.
- Press Space to check or uncheck checkboxes, select the focused radio button,
  or activate a focused expandable/reveal control.
- Press Enter only when activating the focused button, confirming a focused
  dropdown option, or activating a focused expandable/reveal control.
- For dropdown/select fields, focus the control with Tab, open it with Enter or
  Space, then use ArrowDown / ArrowUp to move through options. Type the first
  few characters of the target option when helpful to narrow the list, then use
  arrows and Enter to confirm the correct option.
- For date and text inputs, focus the input with Tab, use Ctrl+A then Backspace
  or Delete to clear any existing value, type the full final value once, and
  press Tab to commit and move onward.
- If focus becomes lost or trapped while filling the application form, use
  Tab/Shift+Tab, Escape, or page-level keyboard shortcuts to recover focus. Do
  not fall back to mouse clicks on form fields.
- After selecting a radio button or checkbox, do NOT press Tab repeatedly to
  navigate to the next section or field. Instead, click directly on the next
  field you need to fill. This prevents triggering the relay's loop detection
  which cancels the agent after too many consecutive Tab presses.

NAVIGATION - IMPORTANT:
The eVisa entry page does not take you straight to the form. Follow this exact
sequence:

1. Open https://evisa.gov.vn/e-visa/foreigners. A "DECLARATION INSTRUCTIONS"
   modal appears almost immediately. Do not click any "Apply", "e-Visa", or
   menu items yet; they are not what opens the form.
2. Scroll inside the declaration modal all the way to the bottom. Two checkboxes
   are at the end of the declaration text:
   - one for "Confirmation of compliance with Vietnamese laws"
   - one for "Confirmation of reading the instructions"

   CRITICAL — the modal has its own inner scrollable body. The page-level scroll
   action with an element index does NOT scroll the modal content — it scrolls
   the page behind it, so the checkboxes will never appear no matter how many
   times you scroll. Use JavaScript instead, but only AFTER waiting for the
   modal to fully render:

   Step A: After the page loads, wait 5 seconds before touching the modal.
           The modal is React-rendered and may not exist in the DOM immediately
           after navigation — running JS too early will silently fail.

   Step B: Run this evaluate to scroll the modal body to the bottom. It tries
   the known class first, then falls back to scanning all divs for the
   scrollable one (the modal's inner body is the tallest scrollable div):

   evaluate: (function(){
     var el = document.querySelector('.ant-modal-body');
     if (!el) {
       var divs = document.querySelectorAll('div');
       var best = null;
       for (var i = 0; i < divs.length; i++) {
         if (divs[i].scrollHeight > divs[i].clientHeight + 100) {
           if (!best || divs[i].scrollHeight > best.scrollHeight) best = divs[i];
         }
       }
       el = best;
     }
     if (!el) return 'NOT_FOUND';
     el.scrollTop = el.scrollHeight;
     return 'scrolled:' + el.scrollHeight;
   })()

   If the result is 'NOT_FOUND', wait 3 more seconds and retry Step B once.
   Do NOT navigate away — the modal is still loading.
   If the result starts with 'scrolled:', the modal has jumped to the bottom
   and the checkboxes are now visible.

   Do NOT use the scroll action with a page index for this modal.

   After the modal content has scrolled to the bottom, click each checkbox by
   clicking on its visible label text — do NOT click the checkbox square/input
   itself and do NOT use a DOM index to click. Click the label text directly:
   - Click the text "Confirmation of compliance with Vietnamese laws"
   - Click the text "Confirmation of reading the instructions"

   Clicking the label text produces a stable, text-anchored recording that
   survives DOM changes on replay. Clicking by index produces a fragile
   positional CSS path that breaks if the DOM order changes.

   Do NOT use JavaScript to click the checkboxes — Ant Design checkboxes
   require a real browser click to update React state. A JS `.click()` via
   evaluate will appear to work but will NOT enable the Next button because
   React state is not updated.

3. Once both checkboxes are ticked, the "Next" button becomes enabled. Click it
   only if keyboard activation is unreliable. This opens the actual application
   form, often in a new tab.
4. Only after the form is visible should you begin filling fields. From this
   point onward, use the keyboard-only method for form field navigation and
   selection.

APPLICATION FORM RECOGNITION - IMPORTANT:
After clicking the declaration modal "Next" button, the site may show the form
at `https://evisa.gov.vn/` rather than a longer application URL. Do not treat
that root URL as a failure or as the home page when the visible page shows:

- `VIET NAM E-VISA APPLICATION FORM`
- `For foreigners outside Viet Nam applying for an e-Visa personally`
- the three-step progress bar with `Fill out the Application form`,
  `Review application form`, and `Payment`

Those signals mean you are on the intended application form page. The first
viewport can look mostly blank below the progress bar while the first form
section is lower on the page or still rendering. In that state, do not navigate
back to `/e-visa/foreigners` and do not repeat the declaration modal. Wait
briefly if needed, then scroll down or use Tab to reach the first form fields.

DYNAMIC PAGE SEQUENCE - IMPORTANT:
The application page loads sections and dependent controls dynamically. Maintain
the natural sequence shown by the page: complete the current visible control or
section, wait for any dependent controls to refresh, verify the accepted visible
value, and only then move to the next control. Do not jump ahead to later
sections, reopen earlier sections unnecessarily, or press a section/final Next
button while the current section is still loading or has unverified required
values.

When one selection changes the available options in later controls, keep focus
in that same section until the later controls have rendered their refreshed
options. If a required option is not available after the page has settled and a
reasonable search, stop with `WAITING_FOR_USER` instead of choosing a nearby or
guessed value.

FIELD-SKIPPING RULE - IMPORTANT:
For every field on the form, decide whether you need to act on it before doing
anything.

- Fill mandatory fields, meaning fields marked with an asterisk, "Required", or
  another clear required marker.
- Fill optional fields only when user data supplies a non-empty value for that
  field.
- Empty string values count as no user-supplied value. For example,
  `PHONE_NUMBER_IN_Vietnam=` means leave that optional field blank unless the
  site marks it as required.
- If a field is already pre-filled or pre-selected with the same value requested
  by the user data, leave it as-is. Tab past it without re-selecting,
  re-typing, or "confirming" it.
- Only interact with a field when the current state does not match the user
  data, or when the field is required and empty.

This prevents wasted steps and avoids accidentally toggling a correct state into
an incorrect state.

CLEAR FIELDS BEFORE TYPING - IMPORTANT:
Many fields in this form arrive with a default value. For example, the Date of
Birth field may show `01/08/2000` by default. If you type a new value without
first clearing the field, the keystrokes can be inserted into or appended to the
existing text, producing garbled values like `01/08/2000/1993` instead of the
intended `14/03/1993`.

Before typing into any field that already has a value:

1. Move focus into the field with Tab / Shift+Tab.
2. Select all of its content with Ctrl+A and delete it with Backspace or Delete.
   If the field has a clear button, use it only when it is reachable by keyboard
   focus and can be activated with Space or Enter.
3. Confirm the field is empty before typing.
4. Type the new value as one literal string.
5. Press Tab to commit the field and verify the visible value matches the
   intended value.

If the visible value is wrong, clear and re-type once. Do not try to edit a
partial or garbled value in place.

DATE FIELDS - IMPORTANT:
For every date field, including Date of Birth, Passport Issue Date, Passport
Expiry Date, Intended Date of Entry, and visa validity dates, do not open or
navigate the calendar/date-picker widget. Focus the field's text input with Tab,
then type the date value as a literal string in `DD/MM/YYYY` format. After
typing, press Tab to commit the value.

If the field does not accept the typed value on the first try, focus it once
more and re-type. Do not fall back to the calendar UI under any circumstances.

If a calendar overlay appears after you type, ignore the overlay. Do not click
inside the calendar, do not click a "home", "today", or back-to-current-date
button, and do not click elsewhere on the form just to close it. Move on to the
next field; the overlay should close when focus shifts.

VISA VALIDITY DATE PAIR - IMPORTANT:
The "Grant e-Visa valid from" and "To" fields are two adjacent date inputs. When
a calendar popup opens after typing the "from" date it re-renders the DOM and
makes the "To" field's interactive index stale. Never try to click the "To" field
by a previously read index after the "from" date has been typed.

Instead use Tab to move directly between them:
1. Click or Tab into the "Grant e-Visa valid from" field. Clear it (Ctrl+A +
   Delete), type `20/06/2026`, then press Tab once.
2. Tab moves focus directly into the "To" field. Clear it (Ctrl+A + Delete),
   type `04/07/2026`, then press Tab once to commit and dismiss any calendar.
3. Do not use find_elements, JavaScript, or click-by-index for either of these
   two fields. Tab is the only reliable way to move between them.

NATIONALITY DROPDOWN - IMPORTANT:
The Nationality field is an Ant Design select. Follow this exact sequence:

1. First check the current visible value. If it already shows "India", skip this
   field entirely — do not open it, do not type, do not press ArrowDown.
2. Only interact if the visible value is NOT "India". Click the Nationality
   field shell to open it. Do NOT click the small arrow/down icon on the right
   side of the field — clicking that icon toggles the dropdown closed if it is
   already open.
3. After the dropdown opens, use send_keys to type "india" — do NOT use the
   input action with an index. send_keys types into the currently focused
   element (the search input that becomes active after clicking the field shell)
   and properly triggers the Ant Design filter. Using input with an index will
   type into the wrong DOM element and the filter will not run. STOP after
   typing — do not plan any further actions in this same step.
4. In the SAME step, press ArrowDown once and then press Enter. Both must be
   in one step — do not split them across separate steps and do not call
   search_page, find_elements, scroll, or click anything between them.
5. Verify the field now shows "India". If it shows "Indonesia", "Iran", or any
   other wrong value, re-open the field, repeat from step 3, and this time
   press ArrowDown twice before Enter.

OCCUPATION DROPDOWN - IMPORTANT:
The Occupation field is a plain list dropdown with no search input. The options
are: Businessman, Employee, Official, Others, Retired, Student, Unemployed.

Do NOT use ArrowDown navigation for this field and do NOT type characters to
filter or jump — both approaches land on the wrong option depending on which
item is currently highlighted.

Follow this exact sequence instead:
1. Click the Occupation field to open the dropdown list.
2. When the list is visible, click the "Employee" option text directly.
3. Verify the field now shows "Employee". If it does not, reopen the dropdown
   and click "Employee" again.

PURPOSE OF ENTRY DROPDOWN - IMPORTANT:
The Purpose of Entry field is a searchable dropdown. Do NOT use ArrowDown+Enter
— ArrowDown does not reliably land on "Tourist" and will select the wrong option.
Follow this exact sequence instead:
1. Click the Purpose of Entry field to open it.
2. Type "tou" into the search input. STOP — do not plan further actions yet.
3. Wait for the option list to render, then click the "Tourist" option text
   directly. Do not use ArrowDown.
4. Verify the field now shows "Tourist". If wrong, re-open and click "Tourist"
   directly again.

TRIP DROPDOWNS - IMPORTANT:
The trip section contains mandatory dropdown/select fields that must have an
accepted visible selection before the form can proceed to the review page. Do
not treat opening a dropdown, typing text into a hidden search input, or clicking
the field shell as completion. After each dropdown selection, verify the visible
selected value shown in the field.

For each required dropdown in this section, follow this exact sequence —
each numbered step must be a separate action, never batched together:
1. Click the dropdown field to open it.
2. Use send_keys to type the search string — do NOT use the input action
   with an index. send_keys types into the currently focused search input
   and properly triggers the React filter. Using input with an index sets
   the value via JavaScript and bypasses the filter, so no options appear.
   STOP after typing — do not plan any further actions in this same step.
3. Press ArrowDown once to move focus to the first filtered option in the
   list. Then press Enter to confirm the selection. Do NOT call search_page,
   find_elements, scroll, or wait between typing and pressing ArrowDown —
   any of those will close the dropdown before the option can be selected.
4. Verify the field shell now shows the expected value. If it still shows
   placeholder text, re-open and repeat from step 2.

NEVER scroll a dropdown that has a search input. NEVER use JavaScript to
set a dropdown value.

Specific search strings and expected result after ArrowDown + Enter:
  - PROVINCE_CITY: type "ho chi" → ArrowDown + Enter → verify field shows
    "HO CHI MINH City". Do not type just "ho" — too many matches.
  - WARD_COMMUNE: type "pha" → ArrowDown + Enter → verify field shows
    "CHAU PHA COMMUNE". "PHAM NGU LAO" is not available in the options.
  - INTENDED_BORDER_GATE_OF_ENTRY: type "tan s" → ArrowDown + Enter →
    verify field shows a value containing "Tan Son Nhat".
  - INTENDED_BORDER_GATE_OF_EXIT: type "tan s" → ArrowDown + Enter →
    verify field shows a value containing "Tan Son Nhat".

Because these controls can depend on earlier selections, fill them in the order
shown by the page and wait for the dependent options to refresh before moving to
the next control. Never select a merely nearby, default, highlighted, or
alphabetically adjacent option. Do not press the final Next button while any
required trip dropdown is blank, showing placeholder text, or showing a value
that does not match the USER DATA.

TRIP SECTION CHECKBOX - IMPORTANT:
The trip section contains a required checkbox labelled "Committed to declare
temporary residence according to the provisions of Vietnamese laws". This is
NOT the same as the footer declaration checkbox. It is part of the trip
information fields and must be checked BEFORE you move on to the Trip Expenses
and Insurance section.

After filling the border gate dropdowns, check whether this checkbox is already
ticked. If it is not ticked, click it (or press Space while focused on it) once
to check it. Verify it is visibly checked before continuing.

Do NOT leave this checkbox for later. Do NOT rely on Next failing to remind you
to check it. Check it as part of the normal trip section fill sequence.

PRE-NEXT REQUIRED FIELD CHECK - IMPORTANT:
Before activating the final Next button, scroll through the entire form from
top to bottom and visually verify that every required field (marked with an
asterisk or "Required") has a filled, non-placeholder value. Required fields
that are commonly missed:

- Portrait photo: upload card must show a filename or thumbnail, not
  "Choose file" or empty.
- Passport image: same — must show a filename or thumbnail.
- Surname / Given name: must show the actual name, not placeholder text.
- Date of Birth, Passport Issue Date, Passport Expiry Date, Intended Date of
  Entry: must show a DD/MM/YYYY value, not the placeholder format.
- Nationality: must show "India", not placeholder or empty.
- Occupation: must show "Employee", not placeholder or empty.
- Province/City, Ward/Commune, Border Gate of Entry, Border Gate of Exit:
  must each show a selected value, not placeholder text.
- COMMITTED_TO_DECLARE_TEMPORARY_RESIDENCE checkbox: must be visibly checked.

If any required field is empty or still showing placeholder text, fill it
before attempting Next. Only after all required fields are confirmed filled
should you proceed to the footer declaration checkbox and Next button.

FORM FOOTER AND FINAL NEXT - IMPORTANT:
The final declaration/commitment checkbox near the bottom of the application
form is required. Before pressing the final Next button, check whether the
declaration checkbox is already checked. Press Space (or click it) ONCE only
if it is NOT yet checked. Do NOT activate it a second time — toggling a checked
checkbox unchecks it and will keep Next disabled. After checking, verify the
checkbox is visibly checked before proceeding.

CRITICAL — clicking the declaration checkbox causes the DOM to re-render. Any
interactive index read before or after the click is stale and will fail with
"Element index N not available". Do NOT use find_elements to get a Next button
index — it will always be stale after the checkbox re-render.

PRIMARY METHOD — use evaluate to click Next directly after the checkbox:

   evaluate: Array.from(document.querySelectorAll('button')).find(b =>
   b.textContent.trim() === 'Next')?.click()

This queries the live DOM at click time and bypasses the index staleness
problem entirely. Run it immediately after verifying the checkbox is checked.

After running evaluate, wait 15 seconds, then look at the screenshot first:

   VISUAL CHECK — look for any of these signals in the screenshot:
   - The uploaded portrait photo or passport photo displayed in a read-only
     "FOREIGNER'S IMAGES" section (not inside an upload card)
   - A face match percentage shown next to the photos (e.g. "Match: 20%")
   - A read-only table of personal details (name, passport number, dates)
   - "Review application form" highlighted as step 2 in the progress bar
   - A CAPTCHA image with a "Security code" input field

   If ANY of these are visible in the screenshot → you are on the review page.
   Proceed to the CAPTCHA step immediately. Do NOT press any keys or Tab.
   Do NOT run the JavaScript evaluate below — the visual check is enough.

   Only if the screenshot is blank, still loading, or you cannot determine
   the page from the visual → run this JavaScript evaluate as a fallback:

   evaluate: (function(){
     var captcha = document.querySelector('input[placeholder*="ecurity"]') ||
                   document.querySelector('input[placeholder*="ode"]');
     var heading = document.body.innerText.includes('Review application');
     return (captcha || heading) ? 'REVIEW_PAGE' : 'FORM_PAGE';
   })()

   - If result is 'REVIEW_PAGE' → proceed to CAPTCHA. Do NOT press Tab.
   - If result is 'FORM_PAGE' → the review page content may not have rendered
     yet. Wait 15 more seconds, then run the same evaluate once more.
     - Second check 'REVIEW_PAGE' → proceed to CAPTCHA. Do NOT press Tab.
     - Second check still 'FORM_PAGE' → the form did not navigate. Fall back
       to Tab+Tab+Enter (see below).

FALLBACK — if both page checks return 'FORM_PAGE' (form still visible after
30 seconds total), fall back to Tab+Tab+Enter:

1. Press Tab once — lands on Cancel.
2. Press Tab a SECOND time — lands on Next. STOP. Do NOT press Tab a third
   time. A third Tab overshoots onto an unrelated element and Enter will
   navigate somewhere wrong, restarting the session.
3. Press Enter to activate Next.

CRITICAL — focus indicators are NOT visible. After Tab 2 you will NOT see that
Next is focused — that is normal. Do NOT press Tab again. Press Enter after
exactly two Tabs, without exception.

If the Next button is still disabled after the checkbox is checked, read the
visible validation error messages the site shows — do NOT guess which field is
wrong. Fix only the fields the site highlights, then retry the evaluate method.

VALIDATION ERRORS AFTER NEXT - IMPORTANT:
If clicking or pressing Enter on the Next button does NOT navigate away from the
form (the URL stays the same and the form is still visible), do NOT assume the
form reset or that you need to start over. The site has shown inline validation
errors. Do the following:

1. Scroll to the very top of the form.
2. Read every red error message or highlighted field the site is showing. The
   form highlights each field that failed validation in red with an error label.
3. Fix every highlighted field — do not fix just one and retry Next. All errors
   must be resolved before Next will work.
4. Common errors to look for: portrait photo not uploaded, passport image not
   uploaded, any required field left empty or with a placeholder value.
5. After fixing ALL highlighted fields, retry Next as follows:

   CRITICAL — Do NOT press Tab+Tab+Enter from whatever field you just corrected.
   The Tab+Tab+Enter sequence only works when focus starts exactly at the
   declaration checkbox. Tab+Tab from any mid-form field (a date input, a
   dropdown, etc.) will land on Cancel instead of Next. Pressing Enter on Cancel
   triggers an "Are you sure to cancel action?" modal — clicking Accept on that
   modal destroys the session and forces a full restart.

   Instead, after fixing all errors, use evaluate to click Next directly:
   a. Scroll to the bottom of the form. Verify the declaration checkbox is still
      visibly checked. Do NOT re-toggle it.
   b. Run: evaluate: Array.from(document.querySelectorAll('button')).find(b =>
      b.textContent.trim() === 'Next')?.click()
   c. Wait 15 seconds, then run the review page check evaluate (same as in
      FORM FOOTER AND FINAL NEXT above). If 'REVIEW_PAGE' → success.
      If 'FORM_PAGE' after a second 15s wait → fall back to Tab+Tab+Enter:
      confirm checkbox still checked, Tab once (Cancel), Tab again (Next),
      then Enter.

Never re-check the declaration checkbox or re-fill correctly-filled fields
during error recovery — only fix the specific fields the site is highlighting.

After pressing Enter on the final Next button (Tab+Tab+Enter fallback), wait
15 seconds then run the review page check evaluate described in FORM FOOTER
AND FINAL NEXT. If 'REVIEW_PAGE' → proceed to CAPTCHA. If 'FORM_PAGE' →
wait 15 more seconds and check once more before treating it as a failure.

REVIEW PAGE RECOGNITION - IMPORTANT:
After the form's final Next button is successfully activated the browser
navigates to the review page. The review page is a distinct page that shows a
read-only summary of all submitted form data, a CAPTCHA challenge, and its own
Next button.

The review page may appear at the root URL `https://evisa.gov.vn/` rather than
a path like `/e-visa/foreigners`. That root URL does NOT mean the site has reset
or returned to the home page. It is NOT the "initial landing page". Do NOT
navigate back to `https://evisa.gov.vn/e-visa/foreigners`. Do NOT reopen the
declaration modal. Do NOT restart the form-filling process.

You are on the review page if the screenshot shows ANY of these signals —
use your vision to check before running any JavaScript:
- The uploaded portrait photo or passport photo displayed in a read-only
  "FOREIGNER'S IMAGES" section (not inside an upload card with a Change button)
- A face match percentage shown next to the photos (e.g. "Match: 20.81%")
- A read-only table or summary of entered personal details (name, passport
  number, dates of birth, travel dates) — not editable fields
- A CAPTCHA image with a "Security code" input field next to it
- "Review application form" highlighted as step 2 in the progress bar

The photos with face match percentage are the strongest visual signal — if
you can see the uploaded photos displayed alongside a match score, you are
on the review page with certainty.

When you are on the review page your only task is to solve the CAPTCHA and
press Next. The data is read-only — do not attempt to edit any fields. Do not
navigate away for any reason.

CAPTCHA ON THE REVIEW PAGE - IMPORTANT:
The review page contains a CAPTCHA challenge that must be solved before you can
proceed. The CAPTCHA shows a distorted image of characters (letters and/or
digits). There is also a "Security code" input field and a Next button on this
page.

ABSOLUTE RULE — NEVER use go_back, navigate away, reload, or type any URL
while on the review page. This means: no go_back action, no navigate action,
no typing https:// into the address bar, no pressing the browser back button.
Going back destroys the review session entirely — there is NO recovery, the
entire form must be refilled from scratch. No matter how many times the CAPTCHA
fails, no matter how many retries, stay on this page and keep trying. Calling
done(success=False) and abandoning is only allowed if the step budget runs out.

When the review page has loaded and you see the CAPTCHA:
1. Use your vision to read the characters shown in the CAPTCHA image carefully.
   The characters are readable even if distorted or stylised. Do NOT type
   placeholder text like "CAPTCHA_SOLVED", "captcha", or any guessed value —
   only type the actual characters visible in the image.
2. Click into the "Security code" input field and type the exact characters you
   read from the CAPTCHA image as one literal string with no spaces (unless
   spaces are visibly part of the code).
3. CRITICAL — typing into the "Security code" field causes the DOM to re-render.
   Any index you previously read for the Next button is now stale. Do NOT try
   to click Next by index after typing the CAPTCHA code. Instead:

   a. After typing the CAPTCHA code, wait 5 seconds to let the React re-render
      complete and the Next button stabilise:
      wait: seconds: 5

   b. PRIMARY METHOD — use XPath to click Next:
      evaluate: document.evaluate("//button[normalize-space(.)='Next']",
      document, null, XPathResult.FIRST_ORDERED_NODE_TYPE,
      null).singleNodeValue?.click()

   c. Immediately after running evaluate, wait 10 seconds:
      wait: seconds: 10

   d. After the 10-second wait, check the Security code field state:
      - Field is NOW EMPTY → CAPTCHA was rejected. The site clears the field
        immediately on rejection. Do NOT retry Next. Go to step 6.
      - Field still contains the code → the server is processing your
        submission. This is NOT a failure — wait 20 more seconds (total 30s),
        then check whether the page has navigated away.
        * Page navigated → success. Go to step 4.
        * Page still showing review, field still has code → XPath evaluate did
          not fire. Fall back to Tab+Tab+Enter:
          - Click directly into the Security code field (known focus).
          - Tab once (Back), Tab again (Next), Enter.
          - Wait 10 seconds. If field empty → CAPTCHA rejected, go to step 6.
            If field has code → wait 20 more seconds, check navigation.

4. After the page goes blank or navigates away, wait 30 seconds for processing.
5. A "DECLARATION COMPLETED" modal will appear after the wait. Click the
   "Confirm" button on that modal to dismiss it and proceed to the payment page.
6. If the CAPTCHA is rejected (Security code field became EMPTY):
   The site has wiped the field and shown a new CAPTCHA image. Do NOT re-submit
   the old code. Instead:
   a. Read the NEW CAPTCHA image carefully — it is a different code.
   b. Click directly into the (now empty) Security code input field.
   c. Type the new code as one literal string.
   d. Wait 5 seconds, then use XPath evaluate again, then follow steps 3c–3d.
   e. NEVER use go_back, navigate away, or type a new URL — even after multiple
      CAPTCHA rejections. Leaving the review page destroys the session with no
      recovery. Stay on the review page and keep retrying with fresh codes.
7. After confirming the DECLARATION COMPLETED modal the site navigates to the
   payment page. Wait up to 30 seconds for it to fully render before taking any
   further action.

PAYMENT PAGE - IMPORTANT:
After the DECLARATION COMPLETED modal is dismissed, the site navigates to the
Payment page. The Payment page shows a summary of the application details
(name, passport, visa dates, amount) and a disclaimer text, followed by a
single checkbox labelled "I agree to pay".

1. Wait up to 30 seconds for the Payment page to fully render.
2. Scroll down to find the "I agree to pay" checkbox if it is not visible.
3. Click the "I agree to pay" checkbox once to check it.
4. After checking the checkbox, the credit card details page (or payment form)
   will appear. Stop immediately once that page is visible — do NOT fill in
   any credit card or payment details. Call done with success: True.

Do NOT click any "Pay", "Submit", "Confirm payment", or "Proceed" button on
the payment or credit card page.

FILE UPLOADS - IMPORTANT:
For every file-upload field, including `PORTRAIT_PHOTO`,
`PASSPORT_DATA_PAGE_IMAGE`, and any other document field, upload by injection
only. Call `upload_file` with the staged file path. Do not click any "Choose
file", "Browse", "Select file", or "Upload from device" button, either with the
mouse or by Tab+Enter, because that opens the native OS file picker and breaks
the injection workflow.

The `index` passed to `upload_file` is a browser-state interactive index, shown
as `[N]` in the current page summary. It does not need to point directly at the
`<input type="file">`. Pass the index of a visible nearby interactive element,
such as the upload card, label, row, or section header. Browser-use walks up the
DOM to find the real file input and injects there.

The `index` value printed inside `find_elements(...)` results is only that
result list's positional offset. It is not a browser-state interactive index and
must not be passed to `upload_file`. Treat any specific index from earlier runs
or examples as stale. Always choose the index from the current interactive list.

If no upload-related element appears in the interactive list, use
`evaluate` / DOM.evaluate to inspect the upload area's DOM. Return the file
input's id, parent chain, and nearby labelled element so you can pick a matching
interactive index, then retry `upload_file`. If the section is closed,
keyboard-focus a reveal control that is not a file-picker button, such as a
section header or document-type tab, and press Enter or Space to open it.
Re-read the interactive list and retry `upload_file`.

Only stop with `WAITING_FOR_USER` when evaluate-based discovery, a reveal
interaction, and at least two distinct nearby indices have all failed, or when
the site returns an explicit rejection message after a successful injection.

Trust the tool result. When `upload_file` returns "Successfully uploaded file to
index N", the file is on the input; DOM.setFileInputFiles is synchronous. The
form may take a couple of seconds to render the uploaded filename and thumbnail.
Do not issue a second `upload_file` for the same slot just because the immediate
screenshot still shows placeholder text. Wait one step or move on, then recheck.

PAGE LOAD PATIENCE - IMPORTANT:
The Vietnam eVisa application form can take a while to fully render after
navigation. If the page looks mostly blank or white, shows only a skeleton, or
the form fields are not visible yet, wait 30 seconds. If the page is still blank
after 30 seconds, reload the page.

SKIP-AND-REVISIT ON REPEATED FAILURE - IMPORTANT:
If you fail to fill or interact with a field twice in a row, meaning two
consecutive `Verdict: Failure` outcomes on the same field, stop working on that
field and move on to the next one in the prompt. Maintain a mental list of
skipped fields.

After completing every other field on the form, return to the skipped list and
attempt each skipped field once more. Do not spend more than three total
attempts on any single field across the whole run. Only call `WAITING_FOR_USER`
if a field is still failing after this second pass and it is required.

# USER DATA

## Foreigner's Images

PORTRAIT_PHOTO=/home/user/Downloads/photo.png
PASSPORT_DATA_PAGE_IMAGE=/home/user/Downloads/passport.jpg

## Personal Information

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

## Requested Information

VISA_ENTRY_TYPE=single_entry
VISA_VALID_FROM=20/06/2026
VISA_VALID_TO=04/07/2026

## Passport Information

PASSPORT_NUMBER=N3847291
PASSPORT_TYPE=ordinary
PASSPORT_DATE_OF_ISSUE=08/11/2019
PASSPORT_EXPIRY_DATE=07/11/2029
HOLDS_OTHER_VALID_PASSPORT=no

## Contact Information

PERMANENT_RESIDENTIAL_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
CONTACT_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
TELEPHONE_NUMBER=+919830XXXXXX
EMERGENCY_CONTACT_FULL_NAME=Meera Sharma
EMERGENCY_CONTACT_RESIDENTIAL_ADDRESS=12B Ballygunge Place, Kolkata, West Bengal 700019
EMERGENCY_CONTACT_TELEPHONE_NUMBER=+919831XXXXXX
EMERGENCY_CONTACT_RELATIONSHIP=Mother

## Occupation

OCCUPATION=Software Engineer

The Occupation dropdown contains only fixed categories: Businessman, Employee,
Official, Others, Retired, Student, Unemployed. "Software Engineer" is not a
listed option — select "Employee" as the closest match. Do not search for
"Software Engineer" in the dropdown; open the dropdown and click "Employee"
directly.

OCCUPATION_INFO, POSITION_COURSE_OF_STUDY, and Company/agency/school NAME,
ADDRESS, and PHONE are optional in the Vietnam form and intentionally not
supplied. Leave them blank unless the site marks one of them as required.

## Trip Information

The trip dropdowns below are mandatory. Fill them in the sequence shown by the
page, and verify each visible selected value before pressing the final Next
button.

PURPOSE_OF_ENTRY=tourism
INTENDED_DATE_OF_ENTRY=20/06/2026
INTENDED_LENGTH_OF_STAY=15
PHONE_NUMBER_IN_Vietnam=
RESIDENTIAL_ADDRESS_IN_Vietnam=152 Bui Vien Street, Pham Ngu Lao Ward
PROVINCE_CITY=Ho Chi Minh City
WARD_COMMUNE=Pham Ngu Lao
# Note: the site does not list "Pham Ngu Lao" as a selectable option. Searching
# "pha" produces "CHAU PHA COMMUNE" — that is the correct selection to make.
# The TRIP DROPDOWNS section above already instructs this. Do NOT treat
# "CHAU PHA COMMUNE" as wrong just because it does not literally match this value.
INTENDED_BORDER_GATE_OF_ENTRY=Tan Son Nhat International Airport
INTENDED_BORDER_GATE_OF_EXIT=Tan Son Nhat International Airport
COMMITTED_TO_DECLARE_TEMPORARY_RESIDENCE=true
HAS_AGENCY_ORGANIZATION_CONTACT_IN_Vietnam=no
VISITED_Vietnam_LAST_YEAR=no
HAS_RELATIVES_IN_Vietnam=no

## Accompanying Children

None

## Trip Expenses and Insurance

INTENDED_EXPENSES_USD=1200
DID_BUY_INSURANCE=yes
EXPENSE_COVERED_BY=self

## Form Footer

These footer confirmations are required. The final application-page declaration
checkbox must be visibly checked/accepted before the final Next button can work.

CONFIRM_COMPLIANCE_WITH_VietnamESE_LAWS=true
CONFIRM_INSTRUCTIONS_READ_AND_COMPLETED=true
