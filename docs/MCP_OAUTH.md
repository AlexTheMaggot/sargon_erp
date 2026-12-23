# OAuth 2.1 для SHENOLL MCP

Локальная реализация. На внешнем сервере не включена, ChatGPT в облаке ещё не подключён.
Обычная JWT-авторизация ERP, служебные bearer-ключи MCP и запасной `stdio` не изменены.

## Архитектура и границы

- Django OAuth Toolkit 3.4.2 — сервер авторизации в том же процессе Django. Используется Authorization Code с обязательным PKCE S256, предварительно зарегистрированный confidential client, точный callback и RFC 8707 resource indicator. DCR, CIMD, implicit, password и client credentials не включены.
- Пользователь входит через отдельную Django-форму `/mcp/oauth/login` с существующей учётной записью. Допуск имеют только активные суперпользователи из явного списка ID. Это не автоматическое разрешение всем администраторам или начальникам смены. Каждый запрос авторизации требует согласия на чтение; форма защищена CSRF и связана с запросом, пользователем и ограниченным временем в сессии.
- `mcp:read` разрешает 31 операционный набор. `mcp:admin` разрешает 57 наборов, включая журнал входов и чувствительные данные, только отдельному списку пользователей. При проверке каждого access token повторно проверяются пользователь, клиент, срок, scope и точное назначение токена; `mcp:admin` не выдаётся по умолчанию. Оба профиля предоставляют только чтение соответствующих представлений PostgreSQL. См. [MCP_READONLY.md](MCP_READONLY.md).
- Успешный интерактивный вход в OAuth записывается в журнал ERP с методом `mcp`; согласие в существующей сессии, обмен кода и обновление токенов не считаются новыми входами.
- Access token действует 15 минут; код авторизации — 2 минуты. Refresh token ограничен сутками неактивности, при обновлении меняется, а повторное использование отменённого refresh token отзывает соответствующую цепочку. Авторизация создаёт только собственные записи OAuth и сессии Django; бизнес-данные MCP читает исключительно через отдельные ограниченные роли. Access/refresh token хранятся в виде контрольных хешей, client secret хешируется библиотекой. Краткоживущий authorization code хранится библиотекой в закрытой таблице до обмена/очистки. Все таблицы OAuth исключены из MCP.
- Не выдаём анонимно даже `tools/list`. Публична только конфигурация протокола, без пользовательских данных. Проверяются точные Host и Origin, HTTPS (HTTP только на loopback), выключенный Django DEBUG. Для HTTPS включены Secure cookies сессии и CSRF; JWT-вход ERP не зависит от этих cookies. HTML-формы используют `Referrer-Policy: same-origin`, чтобы браузер сохранял Origin/Referer для проверки CSRF внутри ERP, но не передавал URL внешнему сайту. `Origin: null` не разрешён. Не регистрируем тело token/login-запросов, заголовки авторизации или секреты в логах.

## Отдельная локальная копия

Перед включением подготовьте изолированный PostgreSQL с синтетическими данными и read-only ролями по [инструкции MCP](MCP_READONLY.md#настройка-отдельной-локальной-копии). Не запускайте эти команды против текущей рабочей базы. Используйте отдельное окружение, исходники без рабочего `.env` и свободный локальный порт. Установите `requirements.txt`.

Пример параметров **для локального теста**, не готовая конфигурация реального сервера:

```text
DJANGO_DEBUG=0
SHENOLL_MCP_HTTP_ENABLED=1
SHENOLL_MCP_HTTP_HOSTS=127.0.0.1:8000
SHENOLL_MCP_OAUTH_ENABLED=1
SHENOLL_MCP_OAUTH_ISSUER=http://127.0.0.1:8000
SHENOLL_MCP_OAUTH_CLIENT_ID=shenoll_local_client
SHENOLL_MCP_OAUTH_REDIRECT_URI=http://127.0.0.1:7777/callback
SHENOLL_MCP_OAUTH_USER_IDS=<IDs разрешённых суперпользователей через пробел>
SHENOLL_MCP_OAUTH_ADMIN_USER_IDS=<подмножество предыдущего списка или пустое значение>
```

Укажите отдельные параметры PostgreSQL `SHENOLL_MCP_DB_*` и пароль выбранной ограниченной роли, как в основной инструкции. Для OAuth-only оставьте `SHENOLL_MCP_HTTP_OPERATIONAL_SHA256` и `SHENOLL_MCP_HTTP_ADMIN_SHA256` пустыми. При отсутствии явного включения обоих флагов OAuth-маршрутов нет; некорректная конфигурация не выдаёт токены.

С включёнными флагами **в изолированной копии** выполните `python sargon_erp/manage.py migrate`. Применятся штатные миграции Django OAuth Toolkit. Миграции бизнес-моделей не менялись. В системе нет автоматически созданных клиентов, пользователей или секретов.

Для предварительной регистрации клиента откройте интерактивный `python sargon_erp/manage.py shell` в этом же окружении. Сгенерируйте отдельный сильный client secret в менеджере паролей и введите его скрыто через `getpass`. Пример для нового клиента:

```python
from getpass import getpass
from oauth2_provider.models import get_application_model
from sargon_erp.mcp_readonly.oauth_config import oauth_configuration

config = oauth_configuration()
assert config is not None
Application = get_application_model()
client = Application(
    client_id=config.client_id,
    name='SHENOLL MCP',
    client_type=Application.CLIENT_CONFIDENTIAL,
    authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
    redirect_uris=config.redirect_uri,
    client_secret=getpass('New OAuth client secret: '),
    hash_client_secret=True,
    skip_authorization=False,
)
assert len(client.client_secret) >= 32
client.full_clean()
client.save()
```

Не сохраняйте секрет в коде, параметрах shell, Git, документации или переписке; передайте его доверенному клиенту отдельно. Для локального теста callback должен обрабатываться тестовым клиентом. Обычный запуск ERP обслуживает MCP и OAuth без отдельного процесса.

## Маршруты и будущая настройка ChatGPT

| Маршрут | Назначение |
| --- | --- |
| `/mcp` | Streamable HTTP, Bearer access token |
| `/.well-known/oauth-protected-resource/mcp` | RFC 9728, также есть корневой `/.well-known/oauth-protected-resource` |
| `/.well-known/oauth-authorization-server` | RFC 8414; issuer, адреса авторизации и методы PKCE |
| `/mcp/oauth/authorize` | Запрос и подтверждение доступа; ответ содержит `iss` |
| `/mcp/oauth/login` | Отдельный вход для согласия OAuth |
| `/mcp/oauth/token` | Обмен кода и refresh; client_secret_basic или client_secret_post |
| `/mcp/oauth/revoke` | Отзыв токена с аутентификацией клиента |

После отдельного разрешения на публикацию:

1. В ChatGPT создайте закрытое подключение MCP с режимом OAuth и предварительно зарегистрированным клиентом. Используйте полный публичный HTTPS URL `/mcp`. Скопируйте **точный** callback из интерфейса ChatGPT; не угадывайте его, не добавляйте wildcard. При поддержке RFC 9207 обычно используется `https://chatgpt.com/connector_platform_oauth_redirect`, но источником истины является интерфейс подключения.
2. На сервере задайте HTTPS issuer без завершающего `/`, точный Host, client ID, callback, список разрешённых ID, отдельные DB роли. Примените миграции OAuth и зарегистрируйте клиента вручную. Передайте ему секрет через настройки подключения ChatGPT. Для обычного доступа запросите `mcp:read`, для осознанно разрешённого полного доступа — `mcp:admin`. Не включайте смешанный анонимный режим.
3. Через существующий reverse proxy разрешите только точный `/mcp`, шесть перечисленных OAuth/metadata-маршрутов и второй вариант resource metadata. Не публикуйте весь Django Admin, таблицы, настройки или вспомогательные OAuth URL. Проверяйте доверенную схему HTTPS, точный Host, перезаписывайте forwarded-заголовки. Ограничьте частоту login/authorize/token/revoke и запросов MCP по адресу клиента и объёму; не кешируйте и не записывайте в access/error logs query strings, тела, cookies, заголовки Authorization и ответов Location. Оцените дополнительную защиту публичного входа, включая многофакторную аутентификацию, перед открытием административного профиля.
4. Пройдите реальный OAuth из ChatGPT: интерактивный вход, согласие, обнаружение инструментов, чтение разрешённых данных, автоматическое обновление токена, отзыв и повторный отказ. Проверьте сохранение локального доступа ERP. Открытие данных в облачном чате имеет отдельные последствия для конфиденциальности; проверку начните с безопасных данных.

Для отключения доступа пользователя уберите его ID из разрешённого списка и перезапустите сервис (или деактивируйте учётную запись). Для отзыва OAuth-авторизации используйте RFC 7009 endpoint с действующим refresh token, а при отзыве всего подключения — удаление зарегистрированного клиента с его токенами и кодами либо отключение OAuth. Не ограничивайтесь изменением client secret: уже выданные access token требуется отозвать отдельно. Планируйте периодическую очистку просроченных OAuth-токенов штатной командой `cleartokens`; сохраняйте срок истории refresh-rotation для защиты от повторного использования.

## Проверка

Интеграционные тесты описаны в [MCP_READONLY.md](MCP_READONLY.md#проверка). Они применяют миграции в временном PostgreSQL, регистрируют только синтетического клиента и пользователей, проверяют обнаружение конфигурации, login/consent, PKCE, state, iss, resource, оба профиля, ротируемые токены, отзыв, хешированное хранение и запрет расширения доступа. Реальный OAuth-клиент Python MCP SDK проходит обнаружение, получение согласия и токена, затем вызов инструмента. ChatGPT как облачный клиент и внешний HTTPS за Cloudflare не проверялись и пока не настроены.

Источники: [OpenAI: Authentication](https://developers.openai.com/plugins/build/auth), [Django OAuth Toolkit: settings](https://django-oauth-toolkit.readthedocs.io/en/stable/settings.html).
