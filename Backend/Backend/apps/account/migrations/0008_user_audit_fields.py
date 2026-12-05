from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("account", "0007_user_token_version"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="created_by",
            field=models.PositiveBigIntegerField(blank=True, null=True, verbose_name="创建人ID"),
        ),
        migrations.AddField(
            model_name="user",
            name="deleted_time",
            field=models.DateTimeField(blank=True, null=True, verbose_name="删除时间"),
        ),
        migrations.AddField(
            model_name="user",
            name="updated_by",
            field=models.PositiveBigIntegerField(blank=True, null=True, verbose_name="更新人ID"),
        ),
    ]
