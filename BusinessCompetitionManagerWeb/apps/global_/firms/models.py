"""商社实体：一个账号对应一个商社；注册完成后选择自己的商社。"""

from django.db import models


class Firm(models.Model):
    name = models.CharField('商社名称', max_length=120, unique=True)
    region = models.CharField('地区', max_length=120, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '商社'
        verbose_name_plural = '商社'
        ordering = ['name']

    def __str__(self):
        return self.name
