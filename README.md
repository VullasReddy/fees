# FeeNest

Fee software for many colleges on one website. Each college sees only its own data. Separate from the `college_fees` project.

- Start: double-click `start_feenest.bat`, then http://127.0.0.1:8001/demo/ opens sample accounts.
- Who can log in: FeeNest owner (`/super/`), college admin and students (`/c/<college code>/`).
- Sample passwords: `sample_logins.txt`. New sample data: `venv\Scripts\python.exe manage.py seed --fresh`
- Tests: `venv\Scripts\python.exe manage.py test`
- Owner account for a real site: `manage.py createsuperuser`

## Payments
No payment gateway. Each college enters its own UPI ID in Settings. Students see a UPI QR with the exact amount, pay from any UPI app
straight into the college bank, and type the 12-digit UTR. The college confirms it (one by one, or by uploading the bank statement CSV,
which matches UTR and amount on the same line). Only then is a receipt given. FeeNest never holds money.

## Also built
- Sign up checks the college email with a 6-digit code before the owner can approve.
- Forgot password: a one-time link to the email saved with the login (admin: college email, staff: own email, student: student email).
- Staff logins (Staff page): students, counter payments, UPI check, payments, reminders, reports. No fees, concessions, settings, UPI or bills.
- Fee reminder emails (`manage.py send_reminders`, daily): before the last date and 1, 7, 14 days after. Reminders page has WhatsApp links for students without email.
- Receipt PDF emailed to the student after each payment, if the college saved their email.
- Plan bills (`manage.py make_bills`, monthly; owner page Bills): college pays FeeNest's UPI with the UTR, owner confirms. GST 18% if FEENEST_GSTIN is set.
- On Windows, `daily_jobs.bat` runs both; add it to Task Scheduler. On a server use `deploy/crontab.txt`.
- Without EMAIL_HOST in .env, emails are saved in the `sent_emails` folder instead of being sent.

## Like Jodo, without holding money
- Pay links: each student has a link that opens only their fees, no login, for 60 days (Student page; reminders carry it). "Make a new link" stops old ones.
- Website button: `/c/<code>/pay-fees/` asks the registration number and the last 4 digits of the phone; Settings has code for the college website.
- Fee pages (`/c/<code>/f/<page>/`): application, admission, event fees for anyone. Same UPI and UTR flow, confirmed in UPI check.
- Requests: students ask for more time (up to 90 days) or to split one fee into 2 to 4 monthly parts; the admin approves.
- Yearly fee statement PDF (financial year) for income tax, from the student page, the pay link and the office.
- WhatsApp reminders through Meta's Cloud API, only to parents who agreed, STOP replies honoured, charged on the college bill. See `deploy/WHATSAPP.md`.

## Safety and running a real college
- Cancel a confirmed payment (admin, with a reason): the receipt shows CANCELLED and the fees are pending again.
- Activity log for every money change, setting, UPI/bank change, staff change and owner action (admin: Activity log; owner: Activity log).
- 2-step login with an authenticator app for admins and staff; required for the owner on the live site. Backup codes.
- Late fees per fee: fixed once or per day with a limit and grace days (`manage.py apply_fines`, daily); admin can remove one.
- New academic year: students move up, final-year students marked as left, fees copied a year later.
- Emails go through a queue on the live site (EMAIL_QUEUE=True + email worker), retried up to 5 times.
- Server errors emailed to OWNER_EMAIL and written to logs/feenest.log. Daily backup zip (`manage.py backup`).
- Tests run on SQLite and PostgreSQL (GitHub Actions: .github/workflows/tests.yml).

## Website and more (Jodo-like, without holding money)
- Public site: product sections, Book a demo (owner sees Demo requests), About, Contact, Blog and Case studies (owner writes them), cost calculator,
  service status, security and grievance redressal pages, API guide. Parents can add FeeNest to the phone home screen (PWA).
- Separate bank accounts per fee head (Settings > More bank accounts); a fee chooses its account. Fees of one account are paid at a time.
- Reminders and circulars in English, Telugu or Hindi (per student). Fee circulars on a chosen date (`manage.py send_circulars`).
- Reports: money received per month, paid on time vs late vs pending, by course, section, fee and year.
- Fees for one section, or only for chosen students (registration numbers).
- REST API with per-college keys (Settings > API keys): students, one student's dues, add/change students, payments since a time. Guide at /docs/api/.
- Refunds: the college gives money back from its own account, then writes it down on the receipt (Refund button on the student page).
  Refund voucher PDF, Refunds list with CSV, refunds on the receipt and the yearly statement, net in Reports. A refunded receipt cannot be cancelled.
- Your data (Settings > Your data): download everything as CSV files in one zip, or ask to delete. The owner deletes on request
  (owner > college page); name, PAN, address and FeeNest bills are kept for tax records, everything else is removed.
- Scholarships / fee reimbursement: sanctioned amount comes off the student's fees (earliest first, never already-paid money),
  "still to get from schemes" report, CSV import from the scholarship portal list.
- Tally export (Payments > Tally export): receipts and refunds as Tally XML vouchers, or a day book CSV.
- SMS reminders through any DLT SMS provider (`SMS_URL` in .env), only to families that do not get WhatsApp.
- Student and pay pages in English, Telugu and Hindi (switch at the top, or the student's language).
- Tuition fee certificate (income tax 80C) per financial year; tick "Tuition fee" on fees that count.

## Not built yet
Holding money and settling it later, cards, netbanking, autopay and EMI: these need an RBI-licensed gateway or a lender (NBFC) partner.
Automatic confirmation from the bank needs the college bank's API. SMS and phone OTP need a DLT-registered SMS provider.

## Going live
See `deploy/DEPLOY.md`. On Supabase, every `migrate` turns on row level security and removes the web API roles' rights on all FeeNest tables (Django does not use that API).

## Files
`core/services.py` money rules, `core/access.py` who may open what, `core/views.py` pages, `core/tests.py` tests.
