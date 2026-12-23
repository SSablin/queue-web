Сайт очереди на сдачу лабораторных работ МГТУ им. Баумана.

## Запуск в Docker

1. Скопируйте `.env.example` в `.env` и задайте `DJANGO_SECRET_KEY` и `DB_PASSWORD`.
2. Запустите `docker compose up -d --build`.
3. Примените миграции: `docker compose exec web python manage.py migrate`.
4. Создайте администратора: `docker compose exec web python manage.py createsuperuser`.
5. Откройте `http://localhost:8000/`; админка доступна по адресу `http://localhost:8000/admin/`.

Для локального запуска Django без Compose настройки разработки используют SQLite.
В Compose приложение подключается к PostgreSQL и Redis. Выберите production-настройки
через `DJANGO_SETTINGS_MODULE=application.settings.prod` при развёртывании за HTTPS.

В начальной фазе доступны локальная регистрация/вход, пользовательские роли и группы,
а также журнал аудита изменений в админке. Модели очереди и сдач будут добавлены
следующим этапом.

