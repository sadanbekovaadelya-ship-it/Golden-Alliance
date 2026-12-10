# Как создать Git-репозиторий

На этом компьютере Git не установлен, поэтому репозиторий создаётся вручную по шагам ниже.

## 1. Установка Git (один раз)

```powershell
winget install --id Git.Git -e
```

После установки закройте и снова откройте терминал.

## 2. Представиться (один раз)

```powershell
git config --global user.name "Ваше имя"
git config --global user.email "ваша@почта"
```

## 3. Создать репозиторий и первый коммит

Выполнять в папке проекта `Gold`.

```powershell
git init -b main
git add .
git commit -m "Первая версия: сбор данных, расчёт индекса, сайт, документация"
```

`.gitignore` уже исключает `__pycache__`, `.venv`, служебные файлы базы, `data/history.log`, готовые `.pptx` и картинки презентации.
Начальная база `data/gold.db` (около 8 МБ) попадёт в репозиторий: так сайт запускается сразу с историей.

## 4. Выложить на GitHub

1. Создайте на github.com пустой репозиторий (без README), лучше приватный до защиты.
2. Подключите и отправьте:

```powershell
git remote add origin https://github.com/ИМЯ/РЕПОЗИТОРИЙ.git
git push -u origin main
```

## 5. Дальше в работе

```powershell
git status
git add .
git commit -m "Что изменили и зачем"
git push
```

Правила работы в команде описаны в разделе 10 файла [DEVELOPER.md](DEVELOPER.md).
