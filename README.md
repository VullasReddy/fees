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

## Not built yet
Automatic confirmation from the bank (needs the college bank's API), SMS/WhatsApp sending by itself (needs a paid provider and DLT registration), phone OTP, autopay.

## Going live
See `deploy/DEPLOY.md`. Turn off the Supabase Data API or enable RLS on all tables; Django does not need it.

## Files
`core/services.py` money rules, `core/access.py` who may open what, `core/views.py` pages, `core/tests.py` tests.
