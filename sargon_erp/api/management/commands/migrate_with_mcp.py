import os

from django.core.management import BaseCommand, call_command


class Command(BaseCommand):
    help = 'Run ERP migrations and atomically refresh already provisioned MCP views when enabled.'

    def handle(self, *args, **options):
        def migrate():
            call_command('migrate', interactive=False, verbosity=options['verbosity'], stdout=self.stdout, stderr=self.stderr)

        if os.environ.get('SHENOLL_MCP_HTTP_ENABLED') != '1':
            migrate()
            return

        from sargon_erp.mcp_readonly.deploy import migrate_with_mcp

        profiles = migrate_with_mcp(migrate)
        self.stdout.write(self.style.SUCCESS(f'MCP views synchronized; enabled profiles: {", ".join(profiles) or "none"}.'))
