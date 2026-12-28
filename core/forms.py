from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.files.uploadedfile import UploadedFile

from .models import College, Collection, Course, Fee, PlanRequest, Student, User
from .uploads import checked

RESERVED = {"admin", "super", "login", "logout", "static", "demo", "signup", "api", "www", "feenest"}


KYC_FIELDS = ["name", "legal_name", "org_type", "pan", "gstin", "affiliation", "address", "state", "pincode", "city", "phone", "email",
              "signatory_name", "signatory_role", "signatory_phone", "id_type", "id_last4", "logo", "pan_doc", "reg_doc", "id_doc"]
REQUIRED = set(KYC_FIELDS) - {"gstin", "affiliation"}
FILES = {"logo": (("png", "jpg"), 1, "Logo"), "pan_doc": (("pdf", "png", "jpg"), 3, "PAN card"),
         "reg_doc": (("pdf", "png", "jpg"), 5, "Registration certificate"), "id_doc": (("pdf", "png", "jpg"), 3, "ID proof")}


class KycForm(forms.ModelForm):
    """College details and documents that the FeeNest owner checks before approving."""
    masked = forms.BooleanField(label="The Aadhaar copy shows only the last 4 digits (first 8 are covered)", required=False)

    class Meta:
        model = College
        fields = KYC_FIELDS
        labels = {"name": "College name (shown to students)", "email": "Office email", "phone": "Office mobile"}
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        for n in REQUIRED:
            self.fields[n].required = not (n in FILES and getattr(self.instance, n))
        for n, (kinds, mb, _) in FILES.items():
            self.fields[n].widget = forms.ClearableFileInput(attrs={"accept": ",".join("." + x for x in kinds) + (",.jpeg" if "jpg" in kinds else "")})
            self.fields[n].help_text = (self.fields[n].help_text + " " if self.fields[n].help_text else "") + f"{', '.join(x.upper() for x in kinds)}, up to {mb} MB." + (" Already uploaded: choose a file only to replace it." if getattr(self.instance, n) else "")
        self.fields["id_type"].help_text = "Do not upload a full Aadhaar copy. Use a masked one, or choose PAN."

    def clean_pan(self):
        return self.cleaned_data["pan"].strip().upper()

    def clean_gstin(self):
        return self.cleaned_data["gstin"].strip().upper()

    def _file(self, n):
        f = self.cleaned_data.get(n)
        if isinstance(f, UploadedFile):
            kinds, mb, label = FILES[n]
            return checked(f, kinds, mb, label)
        return f

    def clean_logo(self): return self._file("logo")
    def clean_pan_doc(self): return self._file("pan_doc")
    def clean_reg_doc(self): return self._file("reg_doc")
    def clean_id_doc(self): return self._file("id_doc")

    def clean(self):
        d = super().clean()
        if d.get("gstin") and d.get("pan") and d["gstin"][2:12] != d["pan"]:
            self.add_error("gstin", "The GSTIN does not match the PAN. Characters 3 to 12 of a GSTIN are the PAN.")
        if d.get("id_type") == "aadhaar" and not d.get("masked"):
            self.add_error("masked", "Only a masked Aadhaar copy is accepted.")
        return d


class SignupForm(KycForm):
    slug = forms.SlugField(label="College code", max_length=30, help_text="Used in your web address. Small letters, numbers and hyphens.")
    short_name = forms.CharField(label="Short name (up to 5 letters)", max_length=5)
    admin_name = forms.CharField(label="Your name", max_length=100)
    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Password again", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    agree = forms.BooleanField(label="I agree to the terms and privacy policy. Students pay fees straight into our own bank account, not to FeeNest.",
                               error_messages={"required": "Please agree to continue."})

    class Meta(KycForm.Meta):
        fields = ["slug", "short_name"] + KYC_FIELDS

    def clean_slug(self):
        v = self.cleaned_data["slug"].lower()
        if v in RESERVED or College.objects.filter(slug=v).exists():
            raise forms.ValidationError("This code is taken. Try another.")
        return v

    def clean(self):
        d = super().clean()
        if d.get("password1"):
            if d["password1"] != d.get("password2"):
                self.add_error("password2", "The two passwords do not match.")
            try:
                validate_password(d["password1"], User(username=d.get("slug") or "", email=d.get("email") or ""))
            except forms.ValidationError as e:
                self.add_error("password1", e)
        return d


SECTIONS = [("College", ["slug", "short_name", "name", "legal_name", "org_type", "pan", "gstin", "affiliation"]),
            ("Address and contact", ["address", "city", "state", "pincode", "phone", "email"]),
            ("Authorised person", ["signatory_name", "signatory_role", "signatory_phone", "id_type", "id_last4"]),
            ("Documents", ["logo", "pan_doc", "reg_doc", "id_doc", "masked"]),
            ("Your login", ["admin_name", "password1", "password2", "agree"])]


class InCollege(forms.ModelForm):
    """A form that only offers and checks data of one college."""
    def __init__(self, *a, college, **k):
        super().__init__(*a, **k)
        self.college = college
        self.instance.college = college
        if "course" in self.fields:
            self.fields["course"].queryset = college.courses.all()


class StudentForm(InCollege):
    class Meta:
        model = Student
        fields = ["reg_no", "name", "course", "year", "section", "phone", "email", "parent_name", "parent_phone", "whatsapp_ok", "language", "hostel", "bus", "active"]

    def clean_reg_no(self):
        v = self.cleaned_data["reg_no"].strip().upper()
        if self.instance.user_id and v != self.instance.reg_no:
            raise forms.ValidationError("This student already logs in with the old number, so it cannot be changed.")
        if Student.objects.filter(college=self.college, reg_no=v).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another student has this number.")
        return v


class FeeForm(InCollege):
    class Meta:
        model = Fee
        fields = ["name", "tuition", "amount", "applies_to", "course", "year", "section", "instalments", "first_due", "account",
                  "late_fee", "late_amount", "late_max", "grace_days"]

    only_reg_nos = forms.CharField(label="Only for these students (registration numbers)", required=False,
                                   widget=forms.Textarea(attrs={"rows": 2}),
                                   help_text="Optional. Separate with commas or new lines, like 25001, 25007. Empty = everyone it fits.")

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fields["account"].queryset = self.college.accounts.all()
        self.fields["account"].empty_label = "Main college account"

    def clean_only_reg_nos(self):
        import re
        regs = [x.strip().upper() for x in re.split(r"[,\s]+", self.cleaned_data.get("only_reg_nos") or "") if x.strip()]
        found = {s.reg_no.upper(): s for s in self.college.students.filter(reg_no__in=regs)} if regs else {}
        missing = [r for r in regs if r not in found]
        if missing:
            raise forms.ValidationError("Not found: " + ", ".join(missing[:10]))
        self.only = list(found.values())
        return regs

    def clean(self):
        d = super().clean()
        if d.get("late_fee") and not d.get("late_amount"):
            self.add_error("late_amount", "Enter the late fee amount, or choose No late fee.")
        return d

    def save(self, commit=True):
        fee = super().save(commit)
        if commit and getattr(self, "only", None):
            fee.only_students.set(self.only)
            if hasattr(fee, "_only_ids"):
                del fee._only_ids
        return fee
        widgets = {"first_due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class CourseForm(InCollege):
    class Meta:
        model = Course
        fields = ["name", "years"]

    def clean_name(self):
        v = " ".join(self.cleaned_data["name"].split())
        if self.college.courses.filter(name__iexact=v).exists():
            raise forms.ValidationError("This course is already there.")
        return v


class SettingsForm(forms.ModelForm):
    class Meta:
        model = College
        fields = ["name", "short_name", "color", "logo", "phone", "email"]
        widgets = {"color": forms.TextInput(attrs={"type": "color"}), "logo": forms.ClearableFileInput(attrs={"accept": ".png,.jpg,.jpeg"})}
        help_texts = {"logo": "PNG or JPG, up to 1 MB."}

    def clean_logo(self):
        f = self.cleaned_data.get("logo")
        return checked(f, ("png", "jpg"), 1, "Logo") if isinstance(f, UploadedFile) else f


class UpiForm(forms.ModelForm):
    """Changing where students send money is sensitive, so the admin's password is asked again."""
    password = forms.CharField(label="Your password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
                               help_text="Asked again because this changes where students send money.")

    class Meta:
        model = College
        fields = ["upi_id", "upi_name"]
        help_texts = {"upi_id": "Use the college's own bank account UPI ID, not a personal one."}

    def __init__(self, *a, user, **k):
        super().__init__(*a, **k)
        self.user = user
        self.fields["upi_id"].required = self.fields["upi_name"].required = False

    def clean_upi_id(self):
        return self.cleaned_data["upi_id"].strip().lower()

    def clean(self):
        d = super().clean()
        if not self.user.check_password(d.get("password", "")):
            self.add_error("password", "The password is wrong.")
        if d.get("upi_id") and not d.get("upi_name"):
            self.add_error("upi_name", "Enter the name on the account.")
        return d


class BankForm(UpiForm):
    """Bank account for NEFT/IMPS. Same password check as the UPI ID."""
    class Meta:
        model = College
        fields = ["bank_account_name", "bank_account_no", "bank_ifsc", "bank_name"]
        help_texts = {"bank_account_no": "The college's own current account. Parents send money here from their netbanking."}

    def __init__(self, *a, user, **k):
        forms.ModelForm.__init__(self, *a, **k)
        self.user = user
        for f in self.Meta.fields:
            self.fields[f].required = False

    def clean_bank_ifsc(self):
        return self.cleaned_data["bank_ifsc"].strip().upper()

    def clean_bank_account_no(self):
        return self.cleaned_data["bank_account_no"].replace(" ", "")

    def clean(self):
        d = forms.ModelForm.clean(self)
        if not self.user.check_password(d.get("password", "")):
            self.add_error("password", "The password is wrong.")
        given = [d.get(f) for f in ("bank_account_name", "bank_account_no", "bank_ifsc")]
        if any(given) and not all(given):
            self.add_error(None, "Fill the name, account number and IFSC, or leave all empty to turn bank transfer off.")
        return d


class FeeAccountForm(forms.ModelForm):
    password = forms.CharField(label="Your password", widget=forms.PasswordInput, help_text="Asked again, because this decides where money goes.")

    class Meta:
        from .models import FeeAccount
        model = FeeAccount
        fields = ["name", "upi_id", "upi_name", "bank_account_name", "bank_account_no", "bank_ifsc", "bank_name"]

    def __init__(self, *a, user, **k):
        super().__init__(*a, **k)
        self.user = user
        for f in self.Meta.fields[1:]:
            self.fields[f].required = False

    def clean_upi_id(self):
        return (self.cleaned_data.get("upi_id") or "").strip().lower()

    def clean_bank_ifsc(self):
        return (self.cleaned_data.get("bank_ifsc") or "").strip().upper()

    def clean_bank_account_no(self):
        return (self.cleaned_data.get("bank_account_no") or "").replace(" ", "")

    def clean(self):
        d = super().clean()
        if not self.user.check_password(d.get("password", "")):
            self.add_error("password", "The password is wrong.")
        if not d.get("upi_id") and not d.get("bank_account_no"):
            self.add_error(None, "Give a UPI ID, or a bank account, or both.")
        bank = [d.get(f) for f in ("bank_account_name", "bank_account_no", "bank_ifsc")]
        if any(bank) and not all(bank):
            self.add_error(None, "For the bank account, fill the name, account number and IFSC.")
        if d.get("upi_id") and not d.get("upi_name"):
            self.add_error("upi_name", "Give the name on this UPI account.")
        return d


class RemindForm(forms.ModelForm):
    class Meta:
        model = College
        fields = ["remind_on", "remind_days", "whatsapp_on", "sms_on"]
        help_texts = {"remind_on": "Students with an email get a reminder before the last date, and again 1, 7 and 14 days after it if still unpaid."}

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        from .whatsapp import configured
        if not configured():
            self.fields["whatsapp_on"].disabled = True
            self.fields["whatsapp_on"].help_text = "Not available yet: FeeNest has not connected WhatsApp."
        from .sms import configured as sms_ready
        self.fields["sms_on"].help_text = "SMS goes to the parent's phone when that family does not get WhatsApp."
        if not sms_ready():
            self.fields["sms_on"].disabled = True
            self.fields["sms_on"].help_text = "Not available yet: FeeNest has not connected an SMS provider."


class StaffForm(forms.Form):
    """A login for an office worker. Staff can see students, take counter payments and check UPI payments,
    but cannot change fees, concessions, settings or the UPI account."""
    name = forms.CharField(label="Name", max_length=100)
    login_id = forms.RegexField(label="Login ID", regex=r"^[a-zA-Z][a-zA-Z0-9._-]{2,29}\Z", max_length=30,
                                help_text="Starts with a letter, like ravi or cashier1. Not a student registration number.",
                                error_messages={"invalid": "Use 3 to 30 letters, numbers, dots or hyphens, starting with a letter."})
    email = forms.EmailField(label="Email", help_text="Used if they forget the password.")

    def __init__(self, *a, college, **k):
        super().__init__(*a, **k)
        self.college = college

    def clean_login_id(self):
        v = self.cleaned_data["login_id"].lower()
        if v in RESERVED or User.objects.filter(username=User.make_username(self.college, v)).exists() \
                or self.college.students.filter(reg_no__iexact=v).exists():
            raise forms.ValidationError("This login ID is taken. Try another.")
        return v


class CollectionForm(forms.ModelForm):
    class Meta:
        model = Collection
        fields = ["title", "slug", "description", "amount", "min_amount", "ask_reg_no", "ask_email", "last_date", "active"]
        widgets = {"last_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), "description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *a, college, **k):
        super().__init__(*a, **k)
        self.college = college

    def clean_slug(self):
        v = self.cleaned_data["slug"].lower()
        if self.college.collections.filter(slug=v).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another fee page uses this address.")
        return v

    def save(self, commit=True):
        self.instance.college = self.college
        return super().save(commit)


class CollectionPayForm(forms.Form):
    name = forms.CharField(label="Full name", max_length=100)
    phone = forms.RegexField(label="Mobile number", regex=r"^[6-9]\d{9}\Z", error_messages={"invalid": "Enter a 10-digit mobile number."})
    email = forms.EmailField(label="Email (for the receipt)", required=False)
    reg_no = forms.CharField(label="Registration number", max_length=20, required=False)
    amount = forms.DecimalField(label="Amount (₹)", max_digits=10, decimal_places=2, required=False)

    def __init__(self, *a, collection, **k):
        super().__init__(*a, **k)
        self.collection = collection
        if not collection.ask_email:
            del self.fields["email"]
        if not collection.ask_reg_no:
            del self.fields["reg_no"]
        else:
            self.fields["reg_no"].required = True
        if collection.amount:
            del self.fields["amount"]
        else:
            self.fields["amount"].required = True

    def clean_amount(self):
        v = self.cleaned_data.get("amount")
        low = self.collection.min_amount
        if v is None or v < low or v > 10**7:
            raise forms.ValidationError(f"Enter at least ₹{low:,.0f}.")
        return v


class PlanRequestForm(forms.Form):
    kind = forms.ChoiceField(label="What do you need?", choices=PlanRequest._meta.get_field("kind").choices, widget=forms.RadioSelect)
    new_date = forms.DateField(label="New last date (for more time)", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    parts = forms.TypedChoiceField(label="Number of monthly parts (to pay in parts)", coerce=int, required=False, empty_value=None,
                                   choices=[("", "-"), (2, "2 parts"), (3, "3 parts"), (4, "4 parts")])
    reason = forms.CharField(label="Why? The college office reads this.", max_length=300, widget=forms.Textarea(attrs={"rows": 3}))


class DemoRequestForm(forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.HiddenInput)  # left empty by people; bots fill it

    class Meta:
        from .models import DemoRequest
        model = DemoRequest
        fields = ["name", "college_name", "role", "phone", "email", "city", "students", "message"]
        widgets = {"message": forms.Textarea(attrs={"rows": 3})}


class PostForm(forms.ModelForm):
    class Meta:
        from .models import Post
        model = Post
        fields = ["kind", "title", "slug", "summary", "cover", "body", "published", "published_at"]
        widgets = {"body": forms.Textarea(attrs={"rows": 16}), "published_at": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class CircularForm(forms.ModelForm):
    class Meta:
        from .models import Circular
        model = Circular
        fields = ["title", "message", "to", "course", "year", "send_at"]
        widgets = {"message": forms.Textarea(attrs={"rows": 5}), "send_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")}

    def __init__(self, *a, college, **k):
        super().__init__(*a, **k)
        self.college = college
        self.fields["course"].queryset = college.courses.all()


class ScholarshipForm(InCollege):
    class Meta:
        from .models import Scholarship
        model = Scholarship
        fields = ["scheme", "year", "fee", "amount", "received", "status", "reference", "note"]

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fields["fee"].queryset = self.college.fees.all()
        self.fields["fee"].empty_label = "All fees"

    def clean(self):
        d = super().clean()
        amount, got = d.get("amount") or 0, d.get("received") or 0
        if amount < 0 or got < 0:
            raise forms.ValidationError("Amounts cannot be below zero.")
        if got > amount:
            self.add_error("received", "Received cannot be more than the sanctioned amount.")
        if d.get("status") in ("sanctioned", "part", "received") and amount <= 0:
            self.add_error("amount", "Enter the sanctioned amount.")
        if d.get("status") != "rejected" and amount > 0 and got > 0:  # keep the status in step with the money
            d["status"] = "received" if got >= amount else "part"
        return d
