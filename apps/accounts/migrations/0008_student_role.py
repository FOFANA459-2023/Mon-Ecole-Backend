"""The built-in Student role in every existing school, and the new permissions (courses and forum, internal
mail, students' sign-in) on the built-in staff roles.

Only adds codes: permissions a school changed on its roles are left alone. Directors hold every permission.
"""

from django.db import migrations

GRANTS = {
    "admin_staff": ["students.access", "learning.view", "messages.send", "messages.broadcast"],
    "accountant": ["messages.send"],
    "teacher": ["learning.view", "learning.manage", "messages.send", "messages.broadcast"],
}


def grant(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    School = apps.get_model("schools", "School")
    for key, codes in GRANTS.items():
        for role in Role.objects.filter(key=key, is_system=True):
            role.permissions = sorted(set(role.permissions) | set(codes))
            role.save(update_fields=["permissions"])
    for school in School.objects.exclude(roles__key="student"):
        # A school may already have made its own role called "Student": names are unique.
        taken = Role.objects.filter(school=school, name="Student").exists()
        Role.objects.create(
            school=school,
            key="student",
            name="Student (portal)" if taken else "Student",
            description="Their own courses, homework, published marks, the forum and the internal mail.",
            is_system=True,
            permissions=["learning.view", "messages.send"],
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0007_add_staff_attendance_permission"),
        ("schools", "0004_school_status_deleting"),
    ]

    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
