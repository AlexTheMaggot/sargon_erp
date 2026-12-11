import django.db.models.deletion
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def merge_buyers(apps, schema_editor):
    alias = schema_editor.connection.alias
    buyers = apps.get_model('api', 'SalesBuyer').objects.using(alias)
    contacts = apps.get_model('api', 'SalesContact').objects.using(alias)
    deals = apps.get_model('api', 'SalesDeal').objects.using(alias)
    payments = apps.get_model('api', 'SalesPayment').objects.using(alias)

    for buyer in buyers.prefetch_related(
        models.Prefetch('contacts', queryset=contacts.order_by('pk'))
    ).iterator(chunk_size=500):
        linked_contacts = list(buyer.contacts.all())
        if not linked_contacts:
            continue
        phones = {contact.phone.strip() for contact in linked_contacts if contact.phone.strip()}
        if len(phones) == 1:
            buyer.phone = phones.pop()
        contact_notes = '\n'.join(
            ' · '.join(filter(None, (contact.full_name, contact.phone)))
            for contact in linked_contacts
        )
        buyer.comment = '\n\n'.join(filter(None, (buyer.comment, contact_notes)))
        buyer.save(using=alias, update_fields=['phone', 'comment'])

    for contact in contacts.iterator():
        buyer = buyers.create(name=contact.full_name, phone=contact.phone, address='', comment=contact.comment)
        deals.filter(contact_id=contact.pk).update(buyer_id=buyer.pk)

    payments.filter(deal__isnull=False).update(buyer_id=models.Subquery(
        deals.filter(pk=models.OuterRef('deal_id')).values('buyer_id')[:1]
    ))


def ensure_no_buyers_to_reverse(apps, schema_editor):
    if apps.get_model('api', 'SalesBuyer').objects.using(schema_editor.connection.alias).exists():
        raise IrreversibleError('Cannot split a populated buyer directory back into companies and contacts.')


class Migration(migrations.Migration):
    dependencies = [('api', '0071_supplier_settlements')]

    operations = [
        migrations.RemoveConstraint('salesdeal', 'sales_deal_exactly_one_customer'),
        migrations.RemoveConstraint('salespayment', 'sales_payment_deal_valid'),
        migrations.RemoveConstraint('salescompany', 'sales_company_balance_nonnegative'),
        migrations.RenameModel('SalesCompany', 'SalesBuyer'),
        migrations.RenameField('salesdeal', 'company', 'buyer'),
        migrations.RenameField('salespayment', 'company', 'buyer'),
        migrations.AddField('salesbuyer', 'phone', models.CharField(default='', max_length=50), preserve_default=False),
        migrations.RunPython(merge_buyers, migrations.RunPython.noop),
        migrations.RunSQL('SET CONSTRAINTS ALL IMMEDIATE', migrations.RunSQL.noop),
        migrations.AlterField('salesdeal', 'buyer', models.ForeignKey(
            on_delete=django.db.models.deletion.PROTECT, related_name='deals', to='api.salesbuyer',
        )),
        migrations.AlterField('salespayment', 'buyer', models.ForeignKey(
            on_delete=django.db.models.deletion.PROTECT, related_name='payments', to='api.salesbuyer',
        )),
        migrations.RemoveField('salesdeal', 'contact'),
        migrations.RemoveField('salesbuyer', 'contacts'),
        migrations.DeleteModel('SalesContact'),
        migrations.AddConstraint('salesbuyer', models.CheckConstraint(
            condition=models.Q(balance__gte=0), name='sales_buyer_balance_nonnegative',
        )),
        migrations.AddConstraint('salespayment', models.CheckConstraint(
            condition=models.Q(kind='deposit', deal__isnull=True) | models.Q(
                kind__in=['balance', 'balance_return', 'direct', 'refund'], deal__isnull=False,
            ),
            name='sales_payment_deal_valid',
        )),
        migrations.RunPython(migrations.RunPython.noop, ensure_no_buyers_to_reverse),
    ]
