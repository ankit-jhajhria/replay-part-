~~~~~~~What works generically today:

Text fields → input ✅
Standard dropdowns → select_dropdown ✅
Date/calendar widgets → evaluate ✅
Checkboxes/radios → click ✅
Passport extraction from image → Gemini vision ✅
Required field detection → form explorer ✅
What is form-specific and handled:

React-controlled selects with AJAX options (like RequestedVisaDays) → playwright_focus_and_arrowdown with selectedIndex patch — this detection (reverted_select) happens automatically in form explorer for any URL
What is not yet solved for React forms specifically:

Our DOM patch keeps selectedIndex=1 (DOM shows "30") but React's internal state still has "0X". The form's submit handler reads React state → sees "0X" → blocks. This is why the form doesn't advance even after our patch succeeds visually.



~~~~~~~What happened this run:

pfaa immediate: idx=1 val=30 blockedResets=1 ✅ — DOM shows "30" correctly
pfaa state_update: no_fiber ❌ — React fiber couldn't be found for state update
Form submitted → "Error occurred during the application processing. Operation aborted." — server-side error
Agent was now on an error page, tried to go back, and got confused in a loop for the rest of the run
Agent tried to refill the form from scratch but kept failing (date fields missing because error page was loaded)
The state_update: no_fiber problem

The fiber key IS found during deep_diag (that runs before ArrowDown). But by the time state_update runs (after ArrowDown + 300ms wait), React has re-rendered and the fiber reference on the DOM element is stale/detached. So the fiber walk returns no_fiber.

This means our DOM patch (idx=1) works visually but React's internal form state still has "0X". When the form POSTs to the server via JavaScript (AJAX, not traditional <form> submit), it reads from React's form state — not the DOM — and sends RequestedVisaDays=0X. The server rejects "0X" as an invalid value → server error.

The fix: intercept the form submission network call

Since we can't reliably update React state via fiber (the form likely uses React Hook Form which stores values in a useRef, not useState — that's why compType: 'none' shows nothing in fiber walk), the most reliable approach is to intercept the AJAX call and patch the value before it leaves the browser.

Let me implement this in the playwright_focus_and_arrowdown action — after setting the DOM, also install a fetch/XHR interceptor that replaces "0X" with "30" in any outgoing request body: