from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("account", "0006_prepare_django_admin"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="token_version",
            field=models.PositiveIntegerField(default=1, verbose_name="令牌版本"),
        ),
    ]
