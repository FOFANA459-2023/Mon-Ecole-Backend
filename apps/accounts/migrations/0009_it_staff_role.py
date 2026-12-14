"""The built-in IT Staff role in every existing school: they help people sign in, and nothing else."""

from django.db import migrations


def add_role(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    School = apps.get_model("schools", "School")
    for school in School.objects.exclude(roles__key="it_staff"):
        # A school may already have made its own role with this name: names are unique.
        taken = Role.objects.filter(school=school, name="IT Staff").exists()
        Role.objects.create(
            school=school,
            key="it_staff",
            name="IT Staff (built-in)" if taken else "IT Staff",
            description="Helps students, teachers and staff who cannot sign in. Never the Director's account.",
            is_system=True,
            permissions=["messages.send", "users.support"],
        )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0008_student_role")]

    operations = [migrations.RunPython(add_role, migrations.RunPython.noop)]
