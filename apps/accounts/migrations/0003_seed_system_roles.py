"""Batch C Phase 2 — seed system roles per institution. DRAFT, sandbox only.

SELF-CONTAINED: the role -> semantic-key mapping below is an inline copy
of apps/accounts/services/seed_roles.py SYSTEM_ROLE_PERMISSION_SETS as of
authoring time (migrations must never import app code). Keep the two in
sync when the matrix changes.

Runs PER ROLE ROW (per institution, per role code) — two institutions'
``admin`` roles may legitimately differ, and no global grant is made.
Hand-attached permissions NOT in the intended set are REMOVED and
REPORTED (print) — they did nothing before Batch C and would suddenly
grant access once codenames became real (design §1.8). Permissions that
are kept are reported too.

Custom-permission rows are created here explicitly (get_or_create
against the owning model's ContentType) because Django's post_migrate
``create_permissions`` runs AFTER all migrations in a ``migrate`` run —
a data migration that only *looked up* the rows could find them missing.

Reverse migration: no-op by design (never strip grants on reverse).
"""

from django.db import migrations

ROLE_PERMISSION_SETS = {'accountant': ['fees.view',
                'fees.view_collection',
                'fees.collect_payment',
                'fees.generate_invoice',
                'fees.refund',
                'payroll.view',
                'payroll.manage',
                'payroll.mark_paid',
                'payroll.post_accounting',
                'accounting.view',
                'accounting.manage',
                'accounting.post_voucher',
                'accounting.record_expense',
                'accounting.close_cashbook',
                'reports.view'],
 'admin': ['fees.view',
           'fees.view_collection',
           'fees.collect_payment',
           'fees.generate_invoice',
           'fees.refund',
           'fees.manage',
           'payroll.view',
           'payroll.manage',
           'payroll.mark_paid',
           'payroll.post_accounting',
           'accounting.view',
           'accounting.manage',
           'accounting.post_voucher',
           'accounting.record_expense',
           'accounting.close_cashbook',
           'students.view',
           'students.manage',
           'guardians.view',
           'guardians.manage',
           'staff.view',
           'staff.manage',
           'leave.approve',
           'academics.view',
           'academics.manage',
           'admissions.view',
           'admissions.manage',
           'attendance.view',
           'attendance.manage',
           'attendance.take_period',
           'attendance.approve_correction',
           'exams.view',
           'exams.manage',
           'exams.enter_marks',
           'exams.lock_marks',
           'results.view',
           'results.manage',
           'results.calculate',
           'results.publish',
           'homework.view',
           'homework.manage',
           'library.view',
           'library.manage',
           'library.issue',
           'transport.view',
           'transport.manage',
           'hostel.view',
           'hostel.manage',
           'hostel.warden',
           'events.view',
           'events.manage',
           'reports.view',
           'reports.manage',
           'audit.view',
           'devices.view',
           'devices.manage',
           'institutions.view',
           'institutions.manage',
           'communications.view',
           'communications.manage',
           'accounts.manage_users',
           'accounts.manage_roles'],
 'assistant_head': ['fees.view',
                    'students.view',
                    'students.manage',
                    'guardians.view',
                    'guardians.manage',
                    'staff.view',
                    'academics.view',
                    'academics.manage',
                    'admissions.view',
                    'attendance.view',
                    'attendance.manage',
                    'attendance.take_period',
                    'attendance.approve_correction',
                    'exams.view',
                    'exams.manage',
                    'exams.enter_marks',
                    'exams.lock_marks',
                    'results.view',
                    'results.manage',
                    'results.calculate',
                    'homework.view',
                    'homework.manage',
                    'library.view',
                    'transport.view',
                    'hostel.view',
                    'events.view',
                    'events.manage',
                    'reports.view',
                    'institutions.view',
                    'communications.view',
                    'communications.manage'],
 'clerk': ['fees.view',
           'fees.view_collection',
           'fees.collect_payment',
           'fees.generate_invoice',
           'fees.refund',
           'payroll.view',
           'payroll.manage',
           'payroll.mark_paid',
           'accounting.view',
           'accounting.manage',
           'accounting.record_expense',
           'reports.view'],
 'driver': ['transport.view', 'transport.driver', 'events.view', 'communications.view'],
 'guardian': ['fees.view',
              'students.view',
              'attendance.view',
              'exams.view',
              'results.view',
              'homework.view',
              'library.view',
              'events.view',
              'communications.view'],
 'head_teacher': ['fees.view',
                  'students.view',
                  'students.manage',
                  'guardians.view',
                  'guardians.manage',
                  'staff.view',
                  'academics.view',
                  'academics.manage',
                  'admissions.view',
                  'attendance.view',
                  'attendance.manage',
                  'attendance.take_period',
                  'attendance.approve_correction',
                  'exams.view',
                  'exams.manage',
                  'exams.enter_marks',
                  'exams.lock_marks',
                  'results.view',
                  'results.manage',
                  'results.calculate',
                  'homework.view',
                  'homework.manage',
                  'library.view',
                  'transport.view',
                  'hostel.view',
                  'events.view',
                  'events.manage',
                  'reports.view',
                  'institutions.view',
                  'communications.view',
                  'communications.manage'],
 'librarian': ['library.view',
               'library.manage',
               'library.issue',
               'students.view',
               'communications.view',
               'events.view'],
 'security': ['devices.view', 'events.view', 'communications.view'],
 'staff': ['events.view', 'communications.view'],
 'student': ['fees.view',
             'students.view',
             'academics.view',
             'attendance.view',
             'exams.view',
             'results.view',
             'homework.view',
             'library.view',
             'events.view',
             'communications.view'],
 'superadmin': ['academics.change_classlevel',
 'academics.manage',
 'academics.view',
 'academics.view_classlevel',
 'accounting.approve_expense',
 'accounting.close_cashbook',
 'accounting.manage',
 'accounting.post_voucher',
 'accounting.record_expense',
 'accounting.view',
 'accounting.void_voucher',
 'accounts.manage_roles',
 'accounts.manage_users',
 'admissions.change_application',
 'admissions.manage',
 'admissions.view',
 'admissions.view_application',
 'attendance.approve_correction',
 'attendance.manage',
 'attendance.take_period',
 'attendance.view',
 'audit.view',
 'communications.manage',
 'communications.view',
 'devices.manage',
 'devices.view',
 'events.manage',
 'events.view',
 'exams.enter_marks',
 'exams.lock_marks',
 'exams.manage',
 'exams.view',
 'fees.approve_waiver',
 'fees.collect_payment',
 'fees.generate_invoice',
 'fees.manage',
 'fees.refund',
 'fees.view',
 'fees.view_collection',
 'guardians.manage',
 'guardians.view',
 'homework.manage',
 'homework.view',
 'hostel.manage',
 'hostel.view',
 'hostel.warden',
 'institutions.manage',
 'institutions.view',
 'leave.apply',
 'leave.approve',
 'library.issue',
 'library.manage',
 'library.view',
 'payroll.approve',
 'payroll.manage',
 'payroll.mark_paid',
 'payroll.post_accounting',
 'payroll.view',
 'punches.manage',
 'punches.view',
 'reports.manage',
 'reports.view',
 'results.calculate',
 'results.manage',
 'results.publish',
 'results.view',
 'staff.manage',
 'staff.view',
 'students.manage',
 'students.view',
 'transport.driver',
 'transport.manage',
 'transport.view'],
 'teacher': ['fees.view',
             'students.view',
             'academics.view',
             'attendance.view',
             'attendance.take_period',
             'exams.view',
             'exams.enter_marks',
             'results.view',
             'homework.view',
             'homework.manage',
             'library.view',
             'events.view',
             'communications.view']}

ROLE_NAMES = {'accountant': 'Accountant',
 'admin': 'Institution Admin',
 'assistant_head': 'Assistant Head Teacher',
 'clerk': 'Clerk',
 'driver': 'Driver',
 'guardian': 'Guardian',
 'head_teacher': 'Head Teacher',
 'librarian': 'Librarian',
 'security': 'Security',
 'staff': 'Office Staff',
 'student': 'Student',
 'superadmin': 'Super Admin',
 'teacher': 'Teacher'}

REGISTRY = {'academics.change_classlevel': (('academics', 'change_classlevel'),),
 'academics.manage': (('academics', 'change_classlevel'),
                      ('academics', 'change_section'),
                      ('academics', 'change_subject'),
                      ('academics', 'change_routineslot')),
 'academics.view': (('academics', 'view_classlevel'),
                    ('academics', 'view_section'),
                    ('academics', 'view_subject'),
                    ('academics', 'view_routineslot')),
 'academics.view_classlevel': (('academics', 'view_classlevel'),),
 'accounting.approve_expense': (('accounting', 'approve_expense'),),
 'accounting.close_cashbook': (('accounting', 'close_cashbook'),),
 'accounting.manage': (('accounting', 'change_journalentry'),),
 'accounting.post_voucher': (('accounting', 'post_voucher'),),
 'accounting.record_expense': (('accounting', 'record_expense'),),
 'accounting.view': (('accounting', 'view_journalentry'), ('accounting', 'view_account')),
 'accounting.void_voucher': (('accounting', 'void_voucher'),),
 'accounts.manage_roles': (('accounts', 'manage_roles'),),
 'accounts.manage_users': (('accounts', 'manage_users'),),
 'admissions.change_application': (('admissions', 'change_application'),),
 'admissions.manage': (('admissions', 'change_application'),),
 'admissions.view': (('admissions', 'view_application'),),
 'admissions.view_application': (('admissions', 'view_application'),),
 'attendance.approve_correction': (('attendance', 'approve_attendance_correction'),),
 'attendance.manage': (('attendance', 'change_dailyattendance'),),
 'attendance.take_period': (('attendance', 'take_period_attendance'),),
 'attendance.view': (('attendance', 'view_dailyattendance'),
                     ('attendance', 'view_periodattendance')),
 'audit.view': (('audit', 'view_auditlog'),),
 'communications.manage': (('communications', 'change_notice'),),
 'communications.view': (('communications', 'view_notice'),),
 'devices.manage': (('devices', 'change_device'),),
 'devices.view': (('devices', 'view_device'),),
 'events.manage': (('events', 'change_event'),),
 'events.view': (('events', 'view_event'),),
 'exams.enter_marks': (('exams', 'enter_marks'),),
 'exams.lock_marks': (('exams', 'lock_marks'),),
 'exams.manage': (('exams', 'change_exam'),),
 'exams.view': (('exams', 'view_exam'), ('exams', 'view_markentry')),
 'fees.approve_waiver': (('fees', 'approve_waiver'),),
 'fees.collect_payment': (('fees', 'collect_payment'),),
 'fees.generate_invoice': (('fees', 'generate_invoice'),),
 'fees.manage': (('fees', 'change_payment'), ('fees', 'change_invoice')),
 'fees.refund': (('fees', 'refund_payment'),),
 'fees.view': (('fees', 'view_payment'), ('fees', 'view_invoice'), ('fees', 'view_moneyreceipt')),
 'fees.view_collection': (('fees', 'view_payment'),),
 'guardians.manage': (('guardians', 'change_guardian'),),
 'guardians.view': (('guardians', 'view_guardian'),),
 'homework.manage': (('homework', 'change_homework'),),
 'homework.view': (('homework', 'view_homework'),),
 'hostel.manage': (('hostel', 'change_hostel'),),
 'hostel.view': (('hostel', 'view_hostel'),),
 'hostel.warden': (('hostel', 'warden_hostel'),),
 'institutions.manage': (('institutions', 'change_institution'),),
 'institutions.view': (('institutions', 'view_institution'),),
 'leave.apply': (('staff', 'apply_leave'),),
 'leave.approve': (('staff', 'approve_leave'),),
 'library.issue': (('library', 'issue_book'),),
 'library.manage': (('library', 'change_book'),),
 'library.view': (('library', 'view_book'),),
 'payroll.approve': (('payroll', 'approve_payroll'),),
 'payroll.manage': (('payroll', 'change_payrollrun'),),
 'payroll.mark_paid': (('payroll', 'mark_payroll_paid'),),
 'payroll.post_accounting': (('payroll', 'post_payroll_accounting'),),
 'payroll.view': (('payroll', 'view_payrollrun'), ('payroll', 'view_payslip')),
 'punches.manage': (('devices', 'change_rawpunch'),),
 'punches.view': (('devices', 'view_rawpunch'),),
 'reports.manage': (('reports', 'change_reportdefinition'),),
 'reports.view': (('reports', 'view_reportdefinition'),),
 'results.calculate': (('results', 'calculate_results'),),
 'results.manage': (('results', 'change_examresult'),),
 'results.publish': (('results', 'publish_results'),),
 'results.view': (('results', 'view_examresult'), ('results', 'view_subjectresult')),
 'staff.manage': (('staff', 'change_staff'),),
 'staff.view': (('staff', 'view_staff'),),
 'students.manage': (('students', 'change_student'),),
 'students.view': (('students', 'view_student'),),
 'transport.driver': (('transport', 'drive_trip'),),
 'transport.manage': (('transport', 'change_vehicle'),),
 'transport.view': (('transport', 'view_vehicle'),)}

# (app_label, custom codename) -> owning model, for creating Permission
# rows when post_migrate has not run yet.
CUSTOM_PERMISSION_MODELS = {('accounting', 'approve_expense'): 'JournalEntry',
 ('accounting', 'close_cashbook'): 'CashbookClosing',
 ('accounting', 'post_voucher'): 'JournalEntry',
 ('accounting', 'record_expense'): 'JournalEntry',
 ('accounting', 'void_voucher'): 'JournalEntry',
 ('accounts', 'manage_roles'): 'Role',
 ('accounts', 'manage_users'): 'User',
 ('attendance', 'approve_attendance_correction'): 'AttendanceCorrection',
 ('attendance', 'take_period_attendance'): 'PeriodAttendance',
 ('exams', 'enter_marks'): 'MarkEntry',
 ('exams', 'lock_marks'): 'MarkEntry',
 ('fees', 'approve_waiver'): 'StudentWaiver',
 ('fees', 'collect_payment'): 'Payment',
 ('fees', 'generate_invoice'): 'Invoice',
 ('fees', 'refund_payment'): 'Refund',
 ('hostel', 'warden_hostel'): 'Hostel',
 ('library', 'issue_book'): 'BookIssue',
 ('payroll', 'approve_payroll'): 'PayrollRun',
 ('payroll', 'mark_payroll_paid'): 'PayrollRun',
 ('payroll', 'post_payroll_accounting'): 'PayrollRun',
 ('results', 'calculate_results'): 'ExamResult',
 ('results', 'publish_results'): 'ExamResult',
 ('staff', 'apply_leave'): 'LeaveRequest',
 ('staff', 'approve_leave'): 'LeaveRequest',
 ('transport', 'drive_trip'): 'TripLog'}


def _permission_rows(apps, semantic_keys):
    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    rows = []
    seen = set()
    for key in semantic_keys:
        for app_label, codename in REGISTRY.get(key, ()):  # unknown key: skip
            perm = Permission.objects.filter(
                content_type__app_label=app_label, codename=codename
            ).first()
            if perm is None:
                model_name = CUSTOM_PERMISSION_MODELS.get((app_label, codename))
                if model_name is None:
                    print(f"  WARNING: no Permission row and no owning model for {{app_label}}.{{codename}} — skipped")
                    continue
                ct = ContentType.objects.get(app_label=app_label, model=model_name.lower())
                perm, _ = Permission.objects.get_or_create(
                    content_type=ct,
                    codename=codename,
                    defaults={"name": f"Can {{codename.replace('_', ' ')}}"},
                )
            if perm.pk not in seen:
                seen.add(perm.pk)
                rows.append(perm)
    return rows


def seed_system_roles(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Institution = apps.get_model("institutions", "Institution")
    for institution in Institution.objects.all():
        print(f"Seeding system roles for {{institution.name_en}} ({{institution.id}})")
        for code, keys in ROLE_PERMISSION_SETS.items():
            role, _ = Role.objects.get_or_create(
                institution=institution,
                code=code,
                defaults={"name": ROLE_NAMES[code], "is_system": True},
            )
            if not role.is_system:
                role.is_system = True
                role.save(update_fields=["is_system"])
            intended = _permission_rows(apps, keys)
            intended_ids = {p.pk for p in intended}
            through = Role.permissions.through
            current_ids = set(
                through.objects.filter(role_id=role.pk).values_list("permission_id", flat=True)
            )
            added = intended_ids - current_ids
            removed = current_ids - intended_ids
            kept = current_ids & intended_ids
            if removed:
                removed_names = sorted(
                    apps.get_model("auth", "Permission").objects.filter(pk__in=removed).values_list("codename", flat=True)
                )
                print(f"  {{code}}: REMOVED hand-attached permissions: {{removed_names}}")
            if kept:
                kept_names = sorted(
                    apps.get_model("auth", "Permission").objects.filter(pk__in=kept).values_list("codename", flat=True)
                )
                print(f"  {{code}}: KEPT existing permissions: {{kept_names}}")
            if added:
                role.permissions.add(*intended_ids & added)
            if removed:
                role.permissions.remove(*removed)
            print(f"  {{code}}: +{{len(added)}} kept={{len(kept)}} removed={{len(removed)}}")


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_batch_c_permissions"),
        ("institutions", "0001_initial"),
        ("fees", "0004_batch_c_permissions"),
        ("payroll", "0002_batch_c_permissions"),
        ("accounting", "0002_batch_c_permissions"),
        ("staff", "0002_batch_c_permissions"),
        ("students", "0001_initial"),
        ("guardians", "0001_initial"),
        ("academics", "0001_initial"),
        ("admissions", "0001_initial"),
        ("attendance", "0002_batch_c_permissions"),
        ("exams", "0002_batch_c_permissions"),
        ("results", "0002_batch_c_permissions"),
        ("homework", "0001_initial"),
        ("library", "0002_batch_c_permissions"),
        ("transport", "0002_batch_c_permissions"),
        ("hostel", "0002_batch_c_permissions"),
        ("events", "0001_initial"),
        ("reports", "0001_initial"),
        ("audit", "0001_initial"),
        ("devices", "0001_initial"),
        ("communications", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_system_roles, noop),
    ]
