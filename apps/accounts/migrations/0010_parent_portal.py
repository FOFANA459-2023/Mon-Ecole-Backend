"""The parent portal opens: the built-in Parent role exists in every school, with no permission of its own."""

from django.db import migrations

DESCRIPTION = "Their own children only: attendance, published marks, homework and news."


def prepare(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    School = apps.get_model("schools", "School")
    Role.objects.filter(key="parent", is_system=True).update(description=DESCRIPTION, permissions=[])
    for school in School.objects.exclude(roles__key="parent"):
        # A school may already have made its own role with this name: names are unique.
        taken = Role.objects.filter(school=school, name="Parent / Guardian").exists()
        Role.objects.create(
            school=school,
            key="parent",
            name="Parent / Guardian (portal)" if taken else "Parent / Guardian",
            description=DESCRIPTION,
            is_system=True,
            permissions=[],
        )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0009_it_staff_role")]

    operations = [migrations.RunPython(prepare, migrations.RunPython.noop)]
