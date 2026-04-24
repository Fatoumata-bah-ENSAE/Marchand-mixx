#!/usr/bin/env bash
# Script de build pour Render.com
# Installe le driver ODBC Microsoft pour SQL Server, puis configure Django.
set -o errexit

echo "=== [1/5] Installation ODBC Driver 17 for SQL Server ==="
# Render tourne sur Ubuntu 22.04
if ! command -v odbcinst &> /dev/null; then
    curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg
    curl -fsSL https://packages.microsoft.com/config/ubuntu/22.04/prod.list \
        | tee /etc/apt/sources.list.d/mssql-release.list
    apt-get update -y
    ACCEPT_EULA=Y apt-get install -y msodbcsql17 unixodbc unixodbc-dev
    echo "ODBC Driver 17 installe."
else
    echo "ODBC deja present."
fi

echo "=== [2/5] Installation des dependances Python ==="
pip install -r requirements.txt

echo "=== [3/5] Fichiers statiques ==="
python manage.py collectstatic --no-input

echo "=== [4/5] Migrations Django (auth + ImpressionQR + UserProfile) ==="
python manage.py migrate --no-input

echo "=== [5/5] Creation des utilisateurs initiaux ==="
python manage.py create_initial_users

echo "=== Build termine ==="
