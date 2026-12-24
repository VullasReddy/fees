"""Starter blog posts and two sample case studies for the public site.

Adds only posts whose web address (slug) is not there yet, so it never overwrites what the owner wrote.
The case studies are clearly marked as samples: replace them with real college stories when you have them.
"""
import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Post

TODAY = timezone.localdate()

BLOG = [
    ("upi-fees-straight-to-college-bank", "upi", 2,
     "How to collect college fees by UPI, straight into your own bank account",
     "UPI is the fastest way for parents to pay. Here is how a college can take UPI fees without a payment company holding the money.",
     """## Why UPI works so well for fees
Almost every parent already pays shopkeepers and bills by UPI. Paying the college the same way means no queue, no cash to count and no trip to the campus.

## Money goes straight to the college
With FeeNest, the student's fee page shows the college's own UPI ID and a QR code with the exact amount. The money lands in the college's bank account in seconds. FeeNest never holds the money and takes no percentage.

## How the office confirms the payment
After paying, the student enters the UPI reference number (UTR). The office sees it under Payment check and confirms it once the money shows in the bank. To save time, the office can upload the bank statement as a CSV file: FeeNest matches each UTR and amount and confirms the payments together.

## The receipt
As soon as a payment is confirmed, the student and parent can download a numbered receipt PDF. The office never writes a receipt by hand again."""),
    ("fee-reminders-that-parents-read", "reminders", 6,
     "Fee reminders that parents actually read",
     "Most late fees are not refusals, they are forgotten dates. A short reminder at the right time, in the right language, fixes most of it.",
     """## Remind before the last date, not after
A friendly message a few days before the last date works better than a warning after it. FeeNest sends reminders before the last date, on the day, and after it, at times the college chooses.

## Use the parent's language
A message in Telugu or Hindi is read and understood by more parents than one in English. In FeeNest every student has a language, and reminders and fee circulars go out in that language.

## Keep it short and include the link
A good reminder says three things: whose fee, how much, and the last date. Then one link that opens the fee page and lets the parent pay at once.

## Only with permission
WhatsApp messages go only to parents who agreed to get them. Everyone else gets email."""),
    ("end-cash-counter-queues", "receipt", 11,
     "Five ways to end long queues at the fee counter",
     "Fee week does not have to mean a queue out of the door. Small changes move most payments online and make the counter faster for the rest.",
     """## 1. Give every student a fee page
When students can see exactly what is due, they stop coming to the counter just to ask.

## 2. Let them pay from home
UPI and bank transfer to the college account mean most parents never need to come in.

## 3. Allow part payments and more time on request
A family that cannot pay all at once can pay in parts, or ask for more time from the fee page. The office approves or rejects in one click, and everything is recorded.

## 4. Make counter receipts instant
For cash, cheque or card at the counter, the cashier finds the student, enters the amount and prints the receipt. No register, no carbon copies.

## 5. Send reminders early
Reminders before the last date spread payments over several days instead of the last one."""),
    ("reading-your-fee-reports", "reports", 16,
     "Reading your fee reports: collected, pending and overdue",
     "Three numbers tell a principal where fee collection stands. Here is what each one means and how to act on it.",
     """## Collected
Money confirmed in the college bank account, against receipts. In FeeNest refunds given back are shown separately, so you also see what the college kept.

## Pending
Everything still to be paid this year, including instalments whose last date has not come yet. Pending is normal; it only means the year is not over.

## Overdue
Fees whose last date has passed and are still not paid. This is the number to act on. Open the overdue list, see students by course and section, and send a reminder to all of them in one go.

## Paid on time
The reports also show how many fees were paid by the last date, paid late, or are still pending. If many are late, move reminders earlier or split big fees into instalments."""),
    ("match-bank-statement-upi", "statement", 21,
     "Matching the bank statement with UPI payments in two minutes",
     "Checking UPI payments one by one against the bank app is slow. Uploading the statement does it for every payment at once.",
     """## The old way
A student says "I paid". Someone opens the bank app, searches for the amount and the reference, and writes it down. With hundreds of students this takes days.

## The FeeNest way
Download the statement from your bank as a CSV file and upload it on the Payment check page. FeeNest looks for each UTR together with the exact amount on the same line.

## What gets confirmed
Only payments whose UTR and amount both match are confirmed. Anything that does not match stays in the list for a person to look at, so nothing is confirmed by mistake.

## Safe by design
Only the college office can confirm payments, and every confirmation is kept in the activity log with who did it and when."""),
]

CASES = [
    ("sample-degree-college-1500-students", "campus", 3,
     "Sample case study: a 1,500-student degree college moves its fee office online",
     "A sample story showing how a typical degree college would set up FeeNest in its first week. Not a real college; replace with a real case study.",
     """## This is a sample
This page shows how a typical college would use FeeNest. The college and its details are an example, not a real customer.

## The starting point
A degree college with B.Com, B.Sc and BBA courses, about 1,500 students, collecting tuition, exam, hostel and bus fees. Fees are paid in cash and by bank transfer, receipts are written by hand, and the office spends the fee weeks answering "how much is pending?"

## Week one
Day 1: the college signs up and uploads its documents; FeeNest approves the account. Day 2: the office adds its courses and imports all students from an Excel sheet. Day 3: it creates its fees once: tuition in four instalments, hostel only for hostel students, bus only for bus students. FeeNest creates every student's dues automatically.

## Going live
The college adds its own UPI ID and bank account, and shares each student's fee link with parents. Reminders are switched on in English and Telugu.

## What the college would look at
How many fees are paid online versus at the counter, how many are paid by the last date, and how long the office spends on receipts and bank checks. A real case study would report these numbers after a full term."""),
    ("sample-junior-college-reminders", "reminders", 9,
     "Sample case study: a junior college uses reminders and part payments",
     "A sample story about using Telugu reminders, part payments and more-time requests to help families pay. Not a real college.",
     """## This is a sample
This page shows how a college could use FeeNest. The college and its details are an example, not a real customer.

## The problem
Many families pay late, not because they will not pay, but because the full amount is due at once and the reminder is a phone call nobody picks up.

## What the college would switch on
Reminders in Telugu a few days before each last date. Part payments, so a family can pay what it can now and the rest later. More-time requests from the fee page, which the office approves or rejects.

## What the office would see
Every request in one list, every part payment on the student's page, and the overdue list shrinking as reminders go out. A real case study would compare late payments before and after one term."""),
]


class Command(BaseCommand):
    help = "Add starter blog posts and two sample case studies (keeps existing posts)."

    def handle(self, *a, **k):
        made = 0
        for kind, rows in ((Post.BLOG, BLOG), (Post.CASE, CASES)):
            for slug, cover, days, title, summary, body in rows:
                if Post.objects.filter(slug=slug).exists():
                    continue
                Post.objects.create(kind=kind, slug=slug, cover=cover, title=title, summary=summary, body=body.strip(), published=True,
                                    published_at=TODAY - datetime.timedelta(days=days))
                made += 1
        self.stdout.write(f"Added {made} posts. Blog: {Post.objects.filter(kind=Post.BLOG, published=True).count()}, "
                          f"case studies: {Post.objects.filter(kind=Post.CASE, published=True).count()}.")
