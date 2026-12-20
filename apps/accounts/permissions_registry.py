"""Single source of truth for permission codes and the default (system) roles.

Codes are stored on roles as plain strings. Adding a module = adding a group here;
existing schools get new system-role permissions by re-running `seed_system_roles`.
"""

MODULES: list[tuple[str, str, list[tuple[str, str]]]] = [
    ("dashboard", "Dashboard", [("dashboard.view", "View the dashboard")]),
    (
        "students",
        "Students",
        [
            ("students.view", "View students"),
            ("students.create", "Create students"),
            ("students.update", "Edit students"),
            ("students.archive", "Archive students"),
            ("students.transfer", "Transfer students"),
            ("students.export", "Export student lists"),
            ("students.access", "Give students their sign-in, reset or suspend it"),
        ],
    ),
    (
        "enrollments",
        "Enrolments",
        [
            ("enrollments.view", "View enrolments"),
            ("enrollments.create", "Enrol students"),
            ("enrollments.update", "Edit enrolments"),
            ("enrollments.cancel", "Cancel enrolments"),
        ],
    ),
    (
        "classes",
        "Classes",
        [
            ("classes.view", "View classes"),
            ("classes.view_all", "See every class and its students (otherwise only assigned classes)"),
            ("classes.manage", "Manage classes"),
        ],
    ),
    ("subjects", "Subjects", [("subjects.view", "View subjects"), ("subjects.manage", "Manage subjects")]),
    (
        "staff",
        "Teachers & staff",
        [
            ("staff.view", "View teachers and staff"),
            ("staff.create", "Add teachers and staff"),
            ("staff.update", "Edit teachers and staff"),
            ("staff.archive", "Archive teachers and staff"),
        ],
    ),
    (
        "finance",
        "Finance",
        [
            ("finance.view", "View fees, invoices and payments"),
            ("finance.fees.manage", "Set up fee categories, fee schedules and student discounts"),
            ("finance.invoice.create", "Create invoices"),
            ("finance.invoice.cancel", "Cancel invoices"),
            ("finance.payment.record", "Record payments"),
            ("finance.payment.reverse", "Reverse payments"),
            ("finance.refund", "Issue refunds"),
            ("finance.expense.create", "Record expenses"),
            ("finance.export", "Export financial data"),
        ],
    ),
    (
        "cash",
        "Cash register",
        [
            ("cash.view", "View the cash register"),
            ("cash.open", "Open a cash session"),
            ("cash.close", "Close a cash session"),
            ("cash.record", "Record cash movements"),
        ],
    ),
    (
        "attendance",
        "Attendance",
        [
            ("attendance.view", "View attendance"),
            ("attendance.record", "Take attendance"),
            ("attendance.edit", "Correct past attendance"),
            ("attendance.staff", "Record staff attendance"),
        ],
    ),
    (
        "grades",
        "Assessments & grades",
        [
            ("grades.view", "View grades"),
            ("grades.enter", "Enter grades"),
            ("grades.submit", "Submit grades for review"),
            ("grades.review", "Review grades"),
            ("grades.publish", "Publish results"),
            ("grades.reopen", "Reopen published grades"),
        ],
    ),
    (
        "learning",
        "Courses & forum",
        [
            ("learning.view", "Open courses, homework and the forum"),
            ("learning.manage", "Set homework and run the forum of one's courses"),
        ],
    ),
    (
        "messages",
        "Internal mail",
        [
            ("messages.send", "Use the school's internal mailbox"),
            ("messages.broadcast", "Write to groups: everyone, all students, all teachers, a class"),
        ],
    ),
    ("reportcards", "Report cards", [("reportcards.generate", "Generate report cards")]),
    ("reports", "Reports", [("reports.view", "View reports"), ("reports.export", "Export reports")]),
    (
        "administration",
        "Administration",
        [
            ("administration.view", "View announcements, calendar and documents"),
            ("administration.manage", "Manage announcements, calendar and documents"),
        ],
    ),
    ("settings", "Settings", [("settings.manage", "Manage school settings")]),
    (
        "users",
        "Users & roles",
        [
            ("users.manage", "Manage users and roles"),
            ("users.support", "Help people sign in: give a new password (never the Director's)"),
        ],
    ),
    ("audit", "Audit log", [("audit.view", "View the audit log")]),
    ("ai", "AI assistant", [("ai.use", "Use AI features")]),
]

ALL_CODES: frozenset[str] = frozenset(code for _, _, perms in MODULES for code, _ in perms)

# The platform owner can do everything a Director can, in every school (teachers and staff included).
OWNER_CODES: frozenset[str] = ALL_CODES


def _codes(*prefixes: str) -> list[str]:
    return sorted(c for c in ALL_CODES if any(c == p or c.startswith(f"{p}.") for p in prefixes))


# The top role inside a school. It always holds every school permission (new modules included) and only the
# platform owner may grant or remove it. The owner is not a school member: see User.is_superuser.
DIRECTOR = "director"

# Students sign in with an account tied to their student record. Their rights are fixed here (a school cannot
# widen them), and they only reach the views that say so: see `student_access` in apps.core.permissions.
STUDENT = "student"
STUDENT_CODES: frozenset[str] = frozenset({"learning.view", "messages.send"})

# Parents sign in to follow their own children, and see nothing else. The role carries no permission, whatever
# a school ticks on it: they only reach the views that say so (`parent_access` in apps.core.permissions), and
# their children come from the parents on each student's record. Someone who also works here has both roles.
PARENT = "parent"

# The school's own technical support. Gives new passwords, and sees no school record, mark or amount.
IT_STAFF = "it_staff"

SYSTEM_ROLES: dict[str, dict] = {
    DIRECTOR: {
        "name": "School Director / Principal",
        "description": "Runs the school: staff and access, students, classes, finances, grades and settings.",
        "permissions": sorted(ALL_CODES),
    },
    "admin_staff": {
        "name": "Administrative Staff",
        "description": "Student registration, records, classes and administrative functions.",
        "permissions": _codes("dashboard", "students", "enrollments", "administration", "messages")
        + [
            "classes.view",
            "classes.view_all",
            "subjects.view",
            "staff.view",
            "attendance.view",
            "attendance.staff",
            "reports.view",
            "learning.view",
        ],
    },
    "accountant": {
        "name": "Accountant",
        "description": "Fees, payments, balances, receipts, cash register and financial reports.",
        "permissions": _codes("finance", "cash")
        + [
            "dashboard.view",
            "students.view",
            "enrollments.view",
            "classes.view",
            "classes.view_all",
            "reports.view",
            "reports.export",
            "messages.send",
        ],
    },
    "teacher": {
        "name": "Teacher",
        "description": "Assigned classes and subjects: student lists, attendance, grades and results.",
        "permissions": [
            "dashboard.view",
            "classes.view",
            "subjects.view",
            "students.view",
            "attendance.view",
            "attendance.record",
            "grades.view",
            "grades.enter",
            "grades.submit",
            "ai.use",
            "learning.view",
            "learning.manage",
            "messages.send",
            "messages.broadcast",
        ],
    },
    IT_STAFF: {
        "name": "IT Staff",
        "description": "Helps students, teachers and staff who cannot sign in. Never the Director's account.",
        "permissions": ["messages.send", "users.support"],
    },
    STUDENT: {
        "name": "Student",
        "description": "Their own courses, homework, published marks, the forum and the internal mail.",
        "permissions": sorted(STUDENT_CODES),
    },
    PARENT: {
        "name": "Parent / Guardian",
        "description": "Their own children only: attendance, published marks, homework and news.",
        "permissions": [],
    },
}
