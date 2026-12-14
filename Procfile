web: gunicorn config.wsgi:application --log-file -
release: python manage.py migrate --noinput && python manage.py tarea_diaria --sin-correo

