import uuid
from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models

from .uploads import doc_path, private_storage

RUPEE = dict(max_digits=10, decimal_places=2)
PHONE = RegexValidator(r"^[6-9]\d{9}$", "Enter a 10-digit mobile number.")


class Plan(models.Model):
    name = models.CharField(max_length=40, unique=True)
    price_month = models.PositiveIntegerField("Price per month (₹)", default=0)
    max_students = models.PositiveIntegerField(default=500)
    summary = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["price_month", "id"]

    def __str__(self):
        return self.name


class College(models.Model):
    PENDING, ACTIVE, SUSPENDED, REJECTED, CLOSED = "pending", "active", "suspended", "rejected", "closed"
    STATUS = [(PENDING, "Waiting for approval"), (ACTIVE, "Active"), (SUSPENDED, "Suspended"), (REJECTED, "Needs changes"), (CLOSED, "Closed, data deleted")]
    ORG_TYPES = [("trust", "Trust"), ("society", "Society"), ("company", "Company (Section 8 or other)"), ("government", "Government"), ("other", "Other")]
    ID_TYPES = [("pan", "PAN card"), ("aadhaar", "Aadhaar (masked copy)"), ("passport", "Passport"), ("dl", "Driving licence")]
    name = models.CharField(max_length=120)
    slug = models.SlugField("College code", max_length=30, unique=True)
    short_name = models.CharField(max_length=5)
    color = models.CharField(max_length=7, default="#14594f", validators=[RegexValidator(r"^#[0-9a-fA-F]{6}\Z", "Use a colour like #14594f.")])
    city = models.CharField(max_length=60)
    phone = models.CharField(max_length=10, validators=[PHONE])
    email = models.EmailField()
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=STATUS, default=PENDING)
    receipt_count = models.PositiveIntegerField(default=0)
    refund_count = models.PositiveIntegerField(default=0)
    sms_on = models.BooleanField("Send SMS reminders", default=False)
    tally_bank = models.CharField("Tally bank ledger", max_length=80, blank=True, default="Bank")
    tally_cash = models.CharField("Tally cash ledger", max_length=80, blank=True, default="Cash")
    # The college asks to delete its data; the FeeNest owner does it. Name, PAN and bills are kept for tax records.
    delete_requested_at = models.DateTimeField(null=True, blank=True)
    delete_requested_by = models.CharField(max_length=160, blank=True)
    delete_reason = models.CharField(max_length=300, blank=True)
    data_deleted_at = models.DateTimeField(null=True, blank=True)
    # Verification details. Checked by the FeeNest owner before the college can use the site.
    legal_name = models.CharField("Registered name (as on PAN)", max_length=150, blank=True)
    org_type = models.CharField("Run by", max_length=12, choices=ORG_TYPES, blank=True)
    pan = models.CharField("College / trust PAN", max_length=10, blank=True,
                           validators=[RegexValidator(r"^[A-Z]{5}[0-9]{4}[A-Z]\Z", "Enter a valid PAN, like AAATS1234Q.")])
    gstin = models.CharField("GSTIN (if any)", max_length=15, blank=True,
                             validators=[RegexValidator(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\Z", "Enter a valid 15-character GSTIN.")])
    address = models.TextField(blank=True)
    state = models.CharField(max_length=40, blank=True)
    pincode = models.CharField(max_length=6, blank=True, validators=[RegexValidator(r"^[1-9][0-9]{5}\Z", "Enter a 6-digit PIN code.")])
    affiliation = models.CharField("University affiliation / AICTE / UGC code", max_length=100, blank=True)
    signatory_name = models.CharField("Authorised person", max_length=100, blank=True)
    signatory_role = models.CharField("Designation", max_length=60, blank=True, help_text="For example Principal or Secretary")
    signatory_phone = models.CharField("Authorised person's mobile", max_length=10, blank=True, validators=[PHONE])
    id_type = models.CharField("ID proof of authorised person", max_length=10, choices=ID_TYPES, blank=True)
    id_last4 = models.CharField("Last 4 digits / characters of that ID", max_length=4, blank=True,
                                validators=[RegexValidator(r"^[A-Za-z0-9]{4}\Z", "Enter exactly 4 letters or digits.")])
    logo = models.FileField(upload_to=doc_path, storage=private_storage, blank=True)
    pan_doc = models.FileField("PAN card copy", upload_to=doc_path, storage=private_storage, blank=True)
    reg_doc = models.FileField("Registration certificate", upload_to=doc_path, storage=private_storage, blank=True,
                               help_text="Trust deed, society registration or company certificate")
    id_doc = models.FileField("ID proof copy", upload_to=doc_path, storage=private_storage, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey("User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    review_note = models.CharField(max_length=300, blank=True)
    # Students pay by UPI straight into this account. Money never passes through FeeNest.
    upi_id = models.CharField("College UPI ID", max_length=100, blank=True,
                              validators=[RegexValidator(r"^[A-Za-z0-9._-]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}\Z", "Enter a UPI ID like collegename@sbi.")])
    upi_name = models.CharField("Name on the account", max_length=60, blank=True, help_text="Students see this name in their UPI app.")
    upi_changed_at = models.DateTimeField(null=True, blank=True)
    # Bank account for NEFT / IMPS payments from netbanking
    bank_account_name = models.CharField("Name on the account", max_length=100, blank=True)
    bank_account_no = models.CharField("Account number", max_length=20, blank=True, validators=[RegexValidator(r"^[0-9]{6,20}\Z", "Use 6 to 20 digits.")])
    bank_ifsc = models.CharField("IFSC", max_length=11, blank=True, validators=[RegexValidator(r"^[A-Z]{4}0[A-Z0-9]{6}\Z", "An IFSC looks like SBIN0001234.")])
    bank_name = models.CharField("Bank and branch", max_length=100, blank=True)
    bank_changed_at = models.DateTimeField(null=True, blank=True)

    @property
    def bank_ready(self):
        return bool(self.bank_account_no and self.bank_ifsc and self.bank_account_name)

    @property
    def any_upi(self):
        return bool(self.upi_id) or self.accounts.exclude(upi_id="").exists()

    @property
    def any_bank(self):
        return self.bank_ready or self.accounts.exclude(bank_account_no="").exists()
    # The college email is checked with a one-time code at sign up.
    email_verified_at = models.DateTimeField(null=True, blank=True)
    otp_hash = models.CharField(max_length=64, blank=True, editable=False)
    otp_sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    otp_tries = models.PositiveSmallIntegerField(default=0, editable=False)
    # Fee reminders by email
    remind_on = models.BooleanField("Send fee reminder emails", default=True)
    remind_days = models.PositiveSmallIntegerField("Days before the last date", default=3, choices=[(1, "1 day"), (3, "3 days"), (5, "5 days"), (7, "7 days")])
    year_changed_at = models.DateTimeField(null=True, blank=True)  # last "new academic year" run
    whatsapp_on = models.BooleanField("Send fee reminders on WhatsApp", default=False,
                                      help_text="Only to parents who agreed. Each message is charged on the FeeNest bill.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class User(AbstractUser):
    """username is '<college code>:<login id>', so two colleges can both have student 25001."""
    SUPER, ADMIN, STAFF, STUDENT = "super", "admin", "staff", "student"
    OFFICE = (ADMIN, STAFF)
    role = models.CharField(max_length=10, choices=[(SUPER, "FeeNest owner"), (ADMIN, "College admin"), (STAFF, "College staff"), (STUDENT, "Student")], default=SUPER)
    college = models.ForeignKey(College, null=True, blank=True, on_delete=models.CASCADE, related_name="users")
    must_change_password = models.BooleanField(default=False)
    # 2-step login with an authenticator app (Google Authenticator, Microsoft Authenticator, ...)
    totp_secret = models.CharField(max_length=40, blank=True, editable=False)
    totp_on = models.BooleanField(default=False)
    totp_last = models.BigIntegerField(default=0, editable=False)  # last 30-second step used, so a code works once
    backup_codes = models.TextField(blank=True, editable=False)  # hashes of one-time backup codes, one per line

    @staticmethod
    def make_username(college, login_id):
        return f"{college.slug}:{login_id.strip().lower()}"

    @property
    def login_id(self):
        return self.username.split(":", 1)[-1]


class Course(models.Model):
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="courses")
    name = models.CharField(max_length=80)
    years = models.PositiveSmallIntegerField("Course length (years)", default=4, choices=[(i, f"{i} years") for i in range(1, 7)])

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["college", "name"], name="course_once_per_college")]

    def __str__(self):
        return self.name


class Student(models.Model):
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="students")
    reg_no = models.CharField("Registration number", max_length=20,
                              validators=[RegexValidator(r"^[A-Za-z0-9-]+\Z", "Use letters, numbers and hyphens only.")])
    name = models.CharField(max_length=100)
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="students")
    year = models.PositiveSmallIntegerField(default=1, choices=[(i, f"Year {i}") for i in range(1, 7)])
    section = models.CharField(max_length=5, blank=True)
    phone = models.CharField(max_length=10, blank=True, validators=[PHONE])
    email = models.EmailField(blank=True)
    parent_name = models.CharField(max_length=100, blank=True)
    parent_phone = models.CharField(max_length=10, blank=True, validators=[PHONE])
    hostel = models.BooleanField("Uses hostel", default=False)
    bus = models.BooleanField("Uses bus", default=False)
    active = models.BooleanField(default=True)
    whatsapp_ok = models.BooleanField("Parent agreed to WhatsApp fee messages", default=False)
    language = models.CharField("Language for messages", max_length=2, default="en", choices=[("en", "English"), ("te", "Telugu"), ("hi", "Hindi")])
    link_key = models.PositiveSmallIntegerField(default=1, editable=False)  # raise it to stop old pay links working
    user = models.OneToOneField(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="student")

    class Meta:
        ordering = ["course__name", "year", "reg_no"]
        constraints = [models.UniqueConstraint(fields=["college", "reg_no"], name="reg_no_once_per_college")]

    def __str__(self):
        return f"{self.reg_no} {self.name}"

    def save(self, *a, **k):
        self.reg_no = self.reg_no.strip().upper()
        super().save(*a, **k)


class Fee(models.Model):
    """A fee the college charges. Saving a new one creates dues for every student it applies to."""
    ALL, HOSTEL, BUS = "all", "hostel", "bus"
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="fees")
    name = models.CharField(max_length=60)
    tuition = models.BooleanField("Tuition fee (for the income tax 80C certificate)", default=False)
    amount = models.DecimalField("Total amount (₹)", **RUPEE, validators=[MinValueValidator(Decimal("1"))])
    applies_to = models.CharField(max_length=10, choices=[(ALL, "All students"), (HOSTEL, "Hostel students"), (BUS, "Bus students")], default=ALL)
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.CASCADE, help_text="Empty = all courses")
    year = models.PositiveSmallIntegerField(null=True, blank=True, choices=[(i, f"Year {i}") for i in range(1, 7)], help_text="Empty = all years")
    instalments = models.PositiveSmallIntegerField(default=1, choices=[(1, "One payment"), (2, "2 instalments"), (3, "3 instalments"), (4, "4 instalments"),
                                                                     (6, "6 instalments"), (10, "10 instalments"), (12, "12 instalments")])
    first_due = models.DateField("First due date")
    section = models.CharField("Section", max_length=5, blank=True, help_text="Empty = all sections")
    only_students = models.ManyToManyField("Student", blank=True, related_name="own_fees",
                                           help_text="Pick students only for a fee that is just for them. Empty = everyone it fits.")
    account = models.ForeignKey("FeeAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="fees",
                                help_text="Bank account this fee goes to. Empty = the college's main UPI and bank account.")
    NO_FINE, ONCE, PER_DAY = "", "once", "day"
    late_fee = models.CharField("Late fee", max_length=4, blank=True, default=NO_FINE,
                                choices=[(NO_FINE, "No late fee"), (ONCE, "Fixed amount once"), (PER_DAY, "Amount for each day late")])
    late_amount = models.DecimalField("Late fee amount (₹)", **RUPEE, default=0, validators=[MinValueValidator(Decimal("0"))])
    late_max = models.DecimalField("Most late fee per due (₹)", **RUPEE, default=0, validators=[MinValueValidator(Decimal("0"))],
                                   help_text="For a fee per day. 0 = no limit.")
    grace_days = models.PositiveSmallIntegerField("Days after the last date before the late fee starts", default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["first_due", "name"]

    def fine_for(self, due_date, today):
        """Late fee for one due on a day, before any waiver."""
        late = (today - due_date).days - self.grace_days
        if self.late_fee == self.NO_FINE or late <= 0 or self.late_amount <= 0:
            return Decimal("0")
        if self.late_fee == self.ONCE:
            return self.late_amount
        f = self.late_amount * late
        return min(f, self.late_max) if self.late_max else f

    def __str__(self):
        return self.name

    def applies(self, s):
        if self.pk:
            if not hasattr(self, "_only_ids"):  # looked up once per fee, not once per student
                self._only_ids = set(self.only_students.values_list("pk", flat=True))
            if self._only_ids:
                return s.pk in self._only_ids
        return ((not self.course_id or self.course_id == s.course_id) and (not self.year or self.year == s.year)
                and (not self.section or self.section.lower() == (s.section or "").lower())
                and (self.applies_to == self.ALL or getattr(s, self.applies_to)))


class Due(models.Model):
    """One amount one student must pay by one date."""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="dues")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="dues")
    fee = models.ForeignKey(Fee, on_delete=models.PROTECT, related_name="dues")
    part = models.PositiveSmallIntegerField(default=1)
    amount = models.DecimalField(**RUPEE)
    concession = models.DecimalField(**RUPEE, default=0)
    due_date = models.DateField()
    label_extra = models.CharField(max_length=40, blank=True)  # set when a due was split on request
    fine = models.DecimalField("Late fee", **RUPEE, default=0)
    fine_waived = models.BooleanField(default=False)
    govt = models.DecimalField("Paid by scholarship", **RUPEE, default=0)  # set by services.allocate_scholarships

    class Meta:
        ordering = ["due_date", "fee__name", "part"]
        constraints = [models.UniqueConstraint(fields=["student", "fee", "part"], name="due_once")]

    @property
    def label(self):
        if self.label_extra:
            return f"{self.fee.name} {self.label_extra}"
        return self.fee.name + (f" ({self.part} of {self.fee.instalments})" if self.fee.instalments > 1 else "")

    @property
    def net(self):
        """What the student pays: amount minus concession and the scholarship share, plus late fee."""
        return self.amount - self.concession - self.govt + self.fine


class Payment(models.Model):
    CREATED, SUBMITTED, PAID, FAILED, CANCELLED = "created", "submitted", "paid", "failed", "cancelled"
    UPI, CASH, BANK, CARD = "upi", "cash", "bank", "card"
    METHODS = [(UPI, "UPI"), (BANK, "Bank transfer (NEFT/IMPS) / cheque"), (CASH, "Cash"), (CARD, "Card (machine at counter)")]
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="payments")
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="payments")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    total = models.DecimalField(**RUPEE)
    method = models.CharField(max_length=10, choices=METHODS)
    status = models.CharField(max_length=10, choices=[(CREATED, "Not paid yet"), (SUBMITTED, "Waiting for college check"), (PAID, "Paid"), (FAILED, "Not accepted"),
                                                      (CANCELLED, "Cancelled")], default=CREATED)
    account = models.ForeignKey("FeeAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="payments")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reference = models.CharField(max_length=60, blank=True)
    receipt_no = models.CharField(max_length=30, blank=True)
    # UPI: 12 digits. NEFT/IMPS: the bank's UTR or reference, 6 to 22 letters and numbers. Kept in capitals.
    utr = models.CharField("Payment reference (UTR)", max_length=22, blank=True, validators=[RegexValidator(r"^[A-Z0-9]{6,22}\Z", "Use 6 to 22 letters and numbers.")])
    submitted_at = models.DateTimeField(null=True, blank=True)
    needs_review = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["college", "receipt_no"], condition=~models.Q(receipt_no=""), name="receipt_once_per_college"),
                       models.UniqueConstraint(fields=["college", "utr"], condition=~models.Q(utr=""), name="utr_once_per_college")]


class PaymentLine(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="lines")
    due = models.ForeignKey(Due, on_delete=models.PROTECT, related_name="lines")
    amount = models.DecimalField(**RUPEE)


class Reminder(models.Model):
    """One reminder email about one due. Kept so the same reminder is never sent twice."""
    BEFORE, LATE = "before", "late"
    EMAIL, WHATSAPP, SMS = "email", "whatsapp", "sms"
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="reminders")
    due = models.ForeignKey(Due, on_delete=models.CASCADE, related_name="reminders")
    kind = models.CharField(max_length=6, choices=[(BEFORE, "Before the last date"), (LATE, "After the last date")])
    round = models.PositiveSmallIntegerField(default=0)
    channel = models.CharField(max_length=8, default=EMAIL, choices=[(EMAIL, "Email"), (WHATSAPP, "WhatsApp"), (SMS, "SMS")])
    to = models.CharField(max_length=254)
    message_id = models.CharField(max_length=120, blank=True)  # WhatsApp message id, to match delivery updates
    status = models.CharField(max_length=12, blank=True)       # sent / delivered / read / failed
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["due", "kind", "round", "channel"], name="reminder_once_per_channel")]


class Invoice(models.Model):
    """What a college owes FeeNest for its software plan for one month."""
    DUE, SUBMITTED, PAID, CANCELLED = "due", "submitted", "paid", "cancelled"
    college = models.ForeignKey(College, on_delete=models.PROTECT, related_name="invoices")
    number = models.CharField(max_length=30, unique=True)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    period = models.DateField(help_text="First day of the month")
    plan_name = models.CharField(max_length=40)
    amount = models.DecimalField(**RUPEE)
    whatsapp_count = models.PositiveIntegerField(default=0)
    whatsapp_amount = models.DecimalField(**RUPEE, default=0)
    gst = models.DecimalField(**RUPEE, default=0)
    total = models.DecimalField(**RUPEE)
    due_date = models.DateField()
    status = models.CharField(max_length=10, default=DUE, choices=[(DUE, "To pay"), (SUBMITTED, "Waiting for FeeNest check"), (PAID, "Paid"), (CANCELLED, "Cancelled")])
    utr = models.CharField(max_length=12, blank=True)
    reference = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=200, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-period", "college__name"]
        constraints = [models.UniqueConstraint(fields=["college", "period"], name="invoice_once_per_month")]


class Collection(models.Model):
    """A fee page anyone can pay, even people who are not students yet: application form, admission, event, hostel deposit."""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="collections")
    title = models.CharField(max_length=80)
    slug = models.SlugField("Page address", max_length=40, help_text="Small letters, numbers and hyphens, like admission-2027.")
    description = models.TextField(blank=True)
    amount = models.DecimalField("Fixed amount (₹)", **RUPEE, null=True, blank=True, validators=[MinValueValidator(Decimal("1"))],
                                 help_text="Leave empty to let the payer type the amount.")
    min_amount = models.DecimalField("Lowest amount (₹)", **RUPEE, default=1, validators=[MinValueValidator(Decimal("1"))])
    ask_reg_no = models.BooleanField("Ask for registration number", default=False)
    ask_email = models.BooleanField("Ask for email", default=True)
    last_date = models.DateField(null=True, blank=True, help_text="Empty = open until you close it.")
    active = models.BooleanField("Open for payments", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["college", "slug"], name="collection_slug_once")]

    def __str__(self):
        return self.title

    @property
    def is_open(self):
        from django.utils import timezone
        return self.active and (not self.last_date or self.last_date >= timezone.localdate())


class CollectionPayment(models.Model):
    CREATED, SUBMITTED, PAID, FAILED, CANCELLED = "created", "submitted", "paid", "failed", "cancelled"
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="collection_payments")
    collection = models.ForeignKey(Collection, on_delete=models.PROTECT, related_name="payments")
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=10, validators=[PHONE])
    email = models.EmailField(blank=True)
    reg_no = models.CharField(max_length=20, blank=True)
    amount = models.DecimalField(**RUPEE)
    status = models.CharField(max_length=10, default=CREATED, choices=[(CREATED, "Not paid yet"), (SUBMITTED, "Waiting for college check"), (PAID, "Paid"), (FAILED, "Not accepted"), (CANCELLED, "Cancelled")])
    utr = models.CharField(max_length=12, blank=True)
    receipt_no = models.CharField(max_length=30, blank=True)
    note = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["college", "utr"], condition=~models.Q(utr=""), name="collection_utr_once")]


class PlanRequest(models.Model):
    """A student asks for more time for one due, or to pay it in smaller monthly parts. The college decides."""
    LATER, SPLIT = "later", "split"
    WAITING, APPROVED, REJECTED = "waiting", "approved", "rejected"
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="plan_requests")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="plan_requests")
    due = models.ForeignKey(Due, on_delete=models.CASCADE, related_name="plan_requests")
    kind = models.CharField(max_length=6, choices=[(LATER, "More time"), (SPLIT, "Pay in parts")])
    new_date = models.DateField(null=True, blank=True)
    parts = models.PositiveSmallIntegerField(null=True, blank=True)
    reason = models.CharField(max_length=300)
    status = models.CharField(max_length=9, default=WAITING, choices=[(WAITING, "Waiting"), (APPROVED, "Approved"), (REJECTED, "Not approved")])
    reply = models.CharField(max_length=200, blank=True)
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    """Who did what and when: money changes, settings, logins to the owner account. Never edited or deleted from the site."""
    college = models.ForeignKey(College, null=True, blank=True, on_delete=models.CASCADE, related_name="audit")
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    who = models.CharField(max_length=160)  # kept as text, so the record stays even if the login is removed
    action = models.CharField(max_length=40)
    text = models.CharField(max_length=400)
    ip = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-at", "-id"]


class QueuedEmail(models.Model):
    """Emails wait here and a worker sends them, so a slow mail server never slows a page."""
    to = models.CharField(max_length=254)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    reply_to = models.CharField(max_length=254, blank=True)
    attach_name = models.CharField(max_length=120, blank=True)
    attach_type = models.CharField(max_length=60, blank=True)
    attach_data = models.BinaryField(blank=True, null=True)
    tries = models.PositiveSmallIntegerField(default=0)
    next_try = models.DateTimeField(db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class FeeAccount(models.Model):
    """An extra bank account of the college for some fees, like a separate account for bus or hostel fees."""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="accounts")
    name = models.CharField("Name, like Bus fees account", max_length=60)
    upi_id = College._meta.get_field("upi_id").clone()
    upi_name = College._meta.get_field("upi_name").clone()
    bank_account_name = models.CharField("Name on the account", max_length=100, blank=True)
    bank_account_no = models.CharField("Account number", max_length=20, blank=True, validators=[RegexValidator(r"^[0-9]{6,20}\Z", "Use 6 to 20 digits.")])
    bank_ifsc = models.CharField("IFSC", max_length=11, blank=True, validators=[RegexValidator(r"^[A-Z]{4}0[A-Z0-9]{6}\Z", "An IFSC looks like SBIN0001234.")])
    bank_name = models.CharField("Bank and branch", max_length=100, blank=True)
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def bank_ready(self):
        return bool(self.bank_account_no and self.bank_ifsc and self.bank_account_name)


class Circular(models.Model):
    """A fee notice sent by email (and WhatsApp when set up) to a group of students on a chosen date, each with their own pay link."""
    ALL, OVERDUE, PENDING = "all", "overdue", "pending"
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="circulars")
    title = models.CharField(max_length=100)
    message = models.TextField(help_text="Each student's pending amount and pay link are added below your message.")
    to = models.CharField("Send to", max_length=8, default=PENDING, choices=[(PENDING, "Students with fees pending"), (OVERDUE, "Students past a last date"), (ALL, "All active students")])
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.CASCADE, help_text="Empty = all courses")
    year = models.PositiveSmallIntegerField(null=True, blank=True, choices=[(i, f"Year {i}") for i in range(1, 7)], help_text="Empty = all years")
    send_at = models.DateTimeField("Send on")
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-send_at"]


class ApiKey(models.Model):
    """A key a college gives to its own ERP or app to read fees and add students. Only a hash is kept."""
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=60)
    prefix = models.CharField(max_length=8, db_index=True)
    key_hash = models.CharField(max_length=64)
    can_write = models.BooleanField("Can add and change students", default=False)
    active = models.BooleanField(default=True)
    last_used = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class DemoRequest(models.Model):
    """'Book a demo' form on the website. The owner sees these as leads."""
    name = models.CharField("Your name", max_length=100)
    college_name = models.CharField("College or institute", max_length=150)
    role = models.CharField("Your role", max_length=60, blank=True)
    phone = models.CharField("Mobile number", max_length=10, validators=[PHONE])
    email = models.EmailField()
    city = models.CharField(max_length=60)
    students = models.PositiveIntegerField("Number of students", null=True, blank=True)
    message = models.TextField("Anything you want us to know", blank=True, max_length=1000)
    status = models.CharField(max_length=10, default="new", choices=[("new", "New"), ("called", "Called"), ("demo", "Demo done"), ("won", "Joined"), ("lost", "Not interested")])
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Post(models.Model):
    """Blog posts and case studies, written by the owner."""
    BLOG, CASE = "blog", "case"
    kind = models.CharField(max_length=4, default=BLOG, choices=[(BLOG, "Blog post"), (CASE, "Case study")])
    title = models.CharField(max_length=150)
    slug = models.SlugField(max_length=80, unique=True)
    summary = models.CharField(max_length=300)
    body = models.TextField(help_text="Plain text. A blank line starts a new paragraph. A line starting with ## is a heading.")
    COVERS = [("", "No picture"), ("upi", "UPI payment"), ("reminders", "Reminders"), ("reports", "Reports"), ("statement", "Bank statement check"),
              ("receipt", "Receipt"), ("campus", "College"), ("about", "Team")]
    cover = models.CharField("Picture", max_length=20, blank=True, choices=COVERS)
    published = models.BooleanField(default=False)
    published_at = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Free photos from Unsplash (free to use under the Unsplash licence). If they cannot load, the drawing in static/img is shown.
    PHOTOS = {"upi": "photo-1741794852942-c4956a127ba2", "reminders": "photo-1705948482595-606e2848c65b", "reports": "photo-1686624386665-4cd01b96d0f6",
              "statement": "photo-1726066012618-f3b5fc6f6593", "receipt": "photo-1549057446-9f5c6ac91a04", "campus": "photo-1760111085279-6c4b6d831acc",
              "about": "photo-1682962232755-f1d051ddb638"}

    class Meta:
        ordering = ["-published_at", "-created_at"]

    def __str__(self):
        return self.title

    @staticmethod
    def photo_url(key, w=800, h=420):
        pid = Post.PHOTOS.get(key)
        return f"https://images.unsplash.com/{pid}?w={w}&h={h}&fit=crop&auto=format&q=70" if pid else ""

    @property
    def photo(self):
        return self.photo_url(self.cover)

    @property
    def photo_big(self):
        return self.photo_url(self.cover, 1200, 630)


class Refund(models.Model):
    """Money the college gave back to a student from its own account. FeeNest never moves it; this is only the record."""
    CASH, BANK, UPI, CHEQUE = "cash", "bank", "upi", "cheque"
    METHODS = [(BANK, "Bank transfer (NEFT/IMPS)"), (UPI, "UPI"), (CHEQUE, "Cheque"), (CASH, "Cash")]
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="refunds")
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="refunds")
    refund_no = models.CharField(max_length=30)
    amount = models.DecimalField(**RUPEE)
    method = models.CharField("Given back by", max_length=10, choices=METHODS)
    reference = models.CharField("UTR / cheque number", max_length=60, blank=True)
    reason = models.CharField(max_length=200)
    refunded_on = models.DateField()
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-refunded_on", "-id"]
        constraints = [models.UniqueConstraint(fields=["college", "refund_no"], name="refund_no_once_per_college")]



class Scholarship(models.Model):
    """A government (or trust) scholarship / fee reimbursement for one student. The sanctioned amount is taken off
    the student's dues of that fee (Due.govt), and tracked as money the college is still to get from the scheme."""
    APPLIED, SANCTIONED, PART, RECEIVED, REJECTED = "applied", "sanctioned", "part", "received", "rejected"
    STATUS = [(APPLIED, "Applied"), (SANCTIONED, "Sanctioned"), (PART, "Part received"), (RECEIVED, "Fully received"), (REJECTED, "Rejected")]
    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="scholarships")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="scholarships")
    scheme = models.CharField("Scheme", max_length=120, help_text="For example the state fee reimbursement scheme, or a trust scholarship")
    year = models.CharField("Academic year", max_length=20, blank=True)
    fee = models.ForeignKey(Fee, null=True, blank=True, on_delete=models.SET_NULL, related_name="scholarships",
                            help_text="The fee it pays for. Leave empty to use it on all fees.")
    amount = models.DecimalField("Sanctioned amount", **RUPEE, default=0)
    received = models.DecimalField("Received from the scheme", **RUPEE, default=0)
    status = models.CharField(max_length=12, choices=STATUS, default=APPLIED)
    reference = models.CharField("Application / sanction number", max_length=60, blank=True)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    @property
    def counts(self):
        """Only sanctioned money comes off the student's fees. Applied or rejected ones do not."""
        return self.status in (self.SANCTIONED, self.PART, self.RECEIVED)

    @property
    def to_get(self):
        return max(self.amount - self.received, 0) if self.counts else 0
