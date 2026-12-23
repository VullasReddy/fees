from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.files.uploadedfile import UploadedFile

from .models import College, Course, Fee, Student, User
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
        fields = ["reg_no", "name", "course", "year", "section", "phone", "email", "parent_name", "parent_phone", "hostel", "bus", "active"]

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
        fields = ["name", "amount", "applies_to", "course", "year", "instalments", "first_due"]
        widgets = {"first_due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class CourseForm(InCollege):
    class Meta:
        model = Course
        fields = ["name"]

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


class RemindForm(forms.ModelForm):
    class Meta:
        model = College
        fields = ["remind_on", "remind_days"]
        help_texts = {"remind_on": "Students with an email get a reminder before the last date, and again 1, 7 and 14 days after it if still unpaid."}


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
