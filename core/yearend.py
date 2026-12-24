"""New academic year: move students up one year, mark final-year students as left, and copy this year's fees to next year."""
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import College, Fee, Student
from .services import add_months, make_dues


def plan(college):
    """What will happen, for the confirm page."""
    active = college.students.filter(active=True).select_related("course")
    leave = [s for s in active if s.year >= s.course.years]
    today = timezone.localdate()
    fees = college.fees.filter(first_due__gt=add_months(today, -12)).order_by("first_due", "name")
    return {"move_up": active.count() - len(leave), "leave": len(leave), "leave_list": leave[:50], "fees": fees}


def run(college, fee_ids, user=None):
    """Returns (moved up, left, fees copied, dues made). Old dues and payments are never touched."""
    with transaction.atomic():
        c = College.objects.select_for_update().get(pk=college.pk)
        active = Student.objects.select_for_update().filter(college=c, active=True).select_related("course")
        leave = [s.pk for s in active if s.year >= s.course.years]
        Student.objects.filter(pk__in=leave).update(active=False)
        moved = Student.objects.filter(college=c, active=True).exclude(pk__in=leave).update(year=F("year") + 1)
        copied, dues = 0, 0
        students = list(Student.objects.filter(college=c, active=True))
        for f in c.fees.filter(pk__in=fee_ids):
            new = Fee.objects.create(college=c, name=f.name, amount=f.amount, applies_to=f.applies_to, course=f.course, year=f.year,
                                     instalments=f.instalments, first_due=add_months(f.first_due, 12), late_fee=f.late_fee,
                                     late_amount=f.late_amount, late_max=f.late_max, grace_days=f.grace_days)
            copied += 1
            dues += make_dues(new, students)
        c.year_changed_at = timezone.now()
        c.save(update_fields=["year_changed_at"])
    return moved, len(leave), copied, dues
