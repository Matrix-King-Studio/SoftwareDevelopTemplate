from django.db import migrations


def prepare_django_admin(apps, schema_editor):
    connection = schema_editor.connection
    tables = set(connection.introspection.table_names())
    admin_user = apps.get_model("auth", "User")
    user_table = admin_user._meta.db_table

    # 已用 account.User 迁移的数据库记录了 auth 迁移，但跳过了内置用户表。
    if user_table not in tables:
        schema_editor.create_model(admin_user)
    else:
        for field in admin_user._meta.local_many_to_many:
            through = field.remote_field.through
            if through._meta.db_table not in tables:
                schema_editor.create_model(through)

    try:
        log_entry = apps.get_model("admin", "LogEntry")
    except LookupError:
        # admin 的初始迁移会建立日志表。
        return

    log_table = log_entry._meta.db_table
    if log_table in tables:
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, log_table)
        if any(
            constraint["columns"] == ["user_id"]
            and constraint["foreign_key"] == (user_table, admin_user._meta.pk.column)
            for constraint in constraints.values()
        ):
            return

        archive_table = f"{log_table}_legacy"
        if archive_table not in tables:
            schema_editor.execute(
                f"CREATE TABLE {schema_editor.quote_name(archive_table)} "
                f"AS SELECT * FROM {schema_editor.quote_name(log_table)}"
            )
        schema_editor.delete_model(log_entry)

    # 旧的用户 ID 属于业务账号。原始日志保存在归档表中。
    schema_editor.create_model(log_entry)


class Migration(migrations.Migration):
    dependencies = [
        ("account", "0005_remove_superuser_flag"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(prepare_django_admin, atomic=False)]
