# Turning on WhatsApp fee reminders

FeeNest sends reminders from ONE WhatsApp business number (yours), with the college name in each message.
Meta charges you per message; FeeNest adds WHATSAPP_PRICE per message to each college's monthly bill.

1. business.facebook.com: make a Meta Business account in your company name and verify the business (GST/registration papers).
2. developers.facebook.com: Create app → Business → add the WhatsApp product. Add a NEW phone number
   (one that is not used in the normal WhatsApp app) and verify it with the code Meta sends.
3. WhatsApp Manager → Message templates → Create. Category: **Utility**. Name: `fee_reminder`. Language: English.
   Body (exactly 6 values):
   ```
   {{1}}: fee reminder for {{2}} ({{3}}). Amount to pay: {{4}}. Last date: {{5}}. Pay by UPI here: {{6}}
   Reply STOP to stop these messages.
   ```
   Give sample values when Meta asks, and wait for approval. Do not add offers or ads, or Meta charges it as marketing.
4. Business settings → System users → add one with admin rights → Generate token with
   `whatsapp_business_messaging` and `whatsapp_business_management`. This is WHATSAPP_TOKEN. Never put it in chat or on GitHub.
5. In .env:
   ```
   WHATSAPP_TOKEN=...
   WHATSAPP_PHONE_ID=...        (WhatsApp → API setup → Phone number ID)
   WHATSAPP_TEMPLATE=fee_reminder
   WHATSAPP_LANG=en
   WHATSAPP_APP_SECRET=...      (App settings → Basic → App secret)
   WHATSAPP_VERIFY_TOKEN=...    (any long random text you choose)
   WHATSAPP_PRICE=0.20          (what you charge colleges per message, in rupees)
   ```
6. WhatsApp → Configuration → Webhook: Callback URL `https://your-domain/hooks/whatsapp/`, Verify token = WHATSAPP_VERIFY_TOKEN.
   Subscribe to `messages`. (This needs the live https site; it does not work on 127.0.0.1.)
   Optional: make the same template in Telugu (language te) and Hindi (hi) and set WHATSAPP_TEMPLATE_TE / WHATSAPP_TEMPLATE_HI.
   Students whose language is Telugu or Hindi then get it in their language.
7. Restart FeeNest. Each college turns on "Send fee reminders on WhatsApp" in Settings, and ticks
   "Parent agreed to WhatsApp fee messages" for each student (or a `whatsapp` column with yes in the import file).

Parents who reply STOP are taken off at once. Delivery and read status show on the Reminders page.
