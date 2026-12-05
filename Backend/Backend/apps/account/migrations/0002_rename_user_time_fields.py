# 时间字段统一命名为 xx_time。RenameField 只改列名,保留已有数据。

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("account", "0001_initial"),
    ]

    operations = [
        migrations.RenameField(model_name="user", old_name="created_at", new_name="created_time"),
        migrations.RenameField(model_name="user", old_name="updated_at", new_name="updated_time"),
    ]
