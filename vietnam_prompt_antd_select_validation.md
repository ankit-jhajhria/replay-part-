Go to https://evisa.gov.vn/e-visa/foreigners and reach the actual Viet Nam
e-visa application form.

This is a focused validation run for the Ant Design virtual select replay path.
The goal is to explicitly record the Nationality dropdown selection, then stop.
Do not continue to the review page.

Navigation:
1. Open https://evisa.gov.vn/e-visa/foreigners.
2. In the "DECLARATION INSTRUCTIONS" modal, scroll inside the modal all the way
   to the bottom. There are two required declaration checkboxes:
   - "Confirmation of compliance with Vietnamese laws"
   - "Confirmation of reading carefully instructions and having completed the
     application"
   Select both checkboxes. Do not activate Next until both are checked.
3. If the form opens in a new tab, switch to it. The correct page shows
   "VIET NAM E-VISA APPLICATION FORM".
4. After Next, do not navigate back to `/e-visa/foreigners` and do not repeat
   the declaration flow. If the page shows the three-step progress bar or looks
   mostly blank below the progress bar, wait briefly and scroll down. That is
   still the correct application form page.

Before Nationality:
1. Upload the portrait photo using the upload_file tool with photo.png.
2. Upload the passport image using the upload_file tool with passport.jpg.
3. Fill these required fields so you can reach the personal information
   dropdowns:
   - Surname / last name: KUMAR
   - Middle and given name / first name: ANIRUDH KUMAR
   - Date of birth: 14/03/1993
   - Sex: Male

Do not click the progress indicator text "Fill out the Application form". It is
only a step label, not the way to open the form.

Nationality target:
1. Do not tab past Nationality.
2. Always interact with the Nationality dropdown even if it already appears to
   show India.
3. Open the Nationality combobox/select.
4. Type or search for India.
5. Wait until the India option is available in the dropdown.
6. Select the India option and verify the visible selected value is India.
7. After Nationality visibly shows India, stop. Do not fill later fields.

Important form rules:
- Upload files only through upload_file injection. Do not open the native file
  picker.
- For date inputs, type the date directly as DD/MM/YYYY. Do not use the calendar
  picker.
- For dropdowns, prefer opening the field, typing the search text, selecting the
  matching option, and verifying the visible selected value.
- If a default value exists in a text/date field, clear it before typing.
