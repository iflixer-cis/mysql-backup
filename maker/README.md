# Резервное копирование MySQL 8.4 в Backblaze B2 с PITR

Пример для отдельной Ubuntu с systemd и MySQL на хосте. Команды на сервере выполняются от root из распакованного каталога. Нужен свежий сервер резервирования без существующих cis-backup, cisbackup и /var/lib/cis-backup. Не устанавливайте комплект поверх работающего бэкапа. Скрипты в templates служат только для генерации.

## 1. Проверьте совместимость на новом сервере

```bash
mysql -NBe "SELECT @@hostname,@@server_uuid,@@version,@@log_bin,@@log_bin_basename,@@binlog_format,@@binlog_encryption,@@gtid_mode,@@partial_revokes,@@binlog_expire_logs_seconds; SHOW BINARY LOGS; SHOW DATABASES"
mysql -e "SELECT PLUGIN_STATUS FROM information_schema.plugins WHERE PLUGIN_NAME='auth_socket'; SELECT table_schema,engine,count(*) FROM information_schema.tables WHERE table_type='BASE TABLE' GROUP BY 1,2"
df -h /var/backups /var/lib/mysql
python3 --version
command -v mysqlbinlog mysqldump
```

Эта версия рассчитана на Python 3.11+, MySQL 8.4, локальный доступ root через сокет, auth_socket ACTIVE, InnoDB, log_bin=1, /var/lib/mysql/binlog.000NNN, ROW, binlog_encryption=OFF, gtid_mode=OFF, partial_revokes=OFF. Если условия отличаются, адаптируйте скрипты до запуска. Для MariaDB и MySQL внутри Docker потребуется другая установка. Проверьте, что свободно больше 15 ГиБ и хватает места под сжатый архив, журналы и рост данных. Не запускайте DDL во время дампа.

Укажите все прикладные базы. Binlog пишется для всего экземпляра. При неполном наборе схем восстановление может прерваться. Выгружаются также несистемные пользователи всего экземпляра и GRANT. Для ролей, нестандартных плагинов и сложных зависимостей учётных записей проверьте восстановление отдельно. При добавлении БД обновите список и права.

## 2. Подготовьте ключи и B2

На доверенном компьютере выполните в отдельном каталоге

```bash
umask 077
age-keygen -o db-02.agekey
age-keygen -y db-02.agekey > recipient
```

Сохраните приватный файл db-02.agekey также в отдельном защищённом хранилище. На сервер передайте только recipient. Подготовьте приватный бакет и новый Application Key с доступом к префиксу mysql/db-02/ для списка, чтения и записи файлов, без удаления. Для rclone может требоваться разрешение просмотра списка бакетов. Проверьте, что префикс пуст. Не копируйте секрет с первого сервера.

В B2 добавьте отдельные правила Lifecycle для каждого префикса, сохранив правила других серверов. Укажите скрытие после загрузки в днях

| Префикс | Дней |
|---|---:|
| mysql/db-02/daily/ | 7 |
| mysql/db-02/weekly/ | 28 |
| mysql/db-02/monthly/ | 183 |
| mysql/db-02/binlog/ | 8 |

Для каждого правила укажите удаление через день после скрытия и отмену незавершённых больших загрузок через 2 дня. Проверьте отсутствие пересечений с общими правилами. Имя db-02 замените везде на своё.

## 3. Установите на новом сервере

Здесь db-02 — уникальный SSH-алиас сервера, flix-cis-backup — пример бакета, app_main и app_logs — примеры имён баз. Подставьте свои значения. Генератор создаёт каталог generated только один раз.

```bash
set -euo pipefail
umask 077
apt-get update
apt-get install -y age zstd rclone
python3 prepare.py db-02 "$(mysql -NBe 'SELECT @@server_uuid')" flix-cis-backup app_main app_logs
install -d -m700 /etc/mysql-backup /var/lib/cis-backup /var/backups/mysql
install -m600 recipient /etc/mysql-backup/recipient
install -m600 /dev/null /etc/mysql-backup/rclone.conf
nano /etc/mysql-backup/rclone.conf
```

Содержимое конфига с вашим ключом

```ini
[b2]
type = b2
account = YOUR_KEY_ID
key = YOUR_APPLICATION_KEY
```

Проверьте доступ и убедитесь, что в выводе нет чужих архивов. При ошибке прав не продолжайте.

```bash
rclone --config=/etc/mysql-backup/rclone.conf lsf b2:flix-cis-backup/mysql/db-02/
cat generated/grants.sql
useradd --system --no-create-home --shell /usr/sbin/nologin cisbackup
mysql < generated/grants.sql
runuser -u cisbackup -- mysql --no-defaults -ucisbackup -e 'SHOW GRANTS'
install -m700 generated/backup.py /usr/local/sbin/cis-backup
install -m700 generated/check.py /usr/local/sbin/cis-backup-check
install -m644 cis-backup*.service cis-backup*.timer /etc/systemd/system/
systemctl daemon-reload
```

Дамп данных запускается как cisbackup. Для экспорта учётных записей и ротации журналов служба использует локальный root. Локальный срок хранения binlog на исходной ВМ был 3 дня. Если действующий срок больше, оставьте его, пока не проверите требования реплик и других бэкапов. Для автономного экземпляра при необходимости можно задать 3 дня командой mysql -e "SET PERSIST binlog_expire_logs_seconds=259200".

## 4. Первый запуск

Номер начального журнала берётся на новом сервере перед первой ротацией. Выполните инициализацию next только один раз. Не копируйте состояние первого сервера и не перезаписывайте next при сбоях.

```bash
test ! -e /var/lib/cis-backup/next
file=$(mysql -NBe 'SHOW BINARY LOG STATUS' | cut -f1)
[[ "$file" =~ ^binlog\.([0-9]+)$ ]] || exit 1
printf '%d\n' "$((10#${BASH_REMATCH[1]}))" > /var/lib/cis-backup/next
systemctl start cis-backup@binlog.service
systemctl enable --now cis-backup@binlog.timer
systemctl start cis-backup@full.service
systemctl start cis-backup@binlog.service
cp /var/lib/cis-backup/size /var/lib/cis-backup/baseline
systemctl enable --now cis-backup@full.timer cis-backup-check.timer
systemctl start cis-backup-check.service
systemctl list-timers 'cis-backup*'
cat /var/lib/cis-backup/status.prom
journalctl -u cis-backup@full -u cis-backup@binlog -n 25
cat /var/lib/cis-backup/latest; echo
cat /var/lib/cis-backup/next; echo
```

Полный снимок в 03:00 UTC. В первый день месяца он попадает в monthly, иначе в воскресенье в weekly, в прочие дни в daily. Закрытые binlog отправляются каждые 15 минут. Локальная проверка каждые 5 минут контролирует таймеры, ошибки, свежесть, место, снижение размера ниже половины первого архива и доступность следующего журнала. Внешние уведомления подключаются отдельно. Если потерян журнал, отметьте разрыв и начните новую проверенную цепочку с полным снимком. Не пропускайте файлы вручную.

## 5. Проверьте восстановление

Перенесите generated/restore.py на доверенный компьютер с Docker, mysql:8.4, Python 3.11+, age, zstd, mysqlbinlog и rclone. Нужен запас диска под архив, развернутые данные и индексы. Для автономной проверки используйте отдельный конфиг rclone с подключением b2 только для чтения. Подставьте путь из latest и номер из next минус один. Проверьте, что выбранный журнал не старше позиции снимка.

```bash
python3 restore.py daily/20270102T030000Z --config /secure/b2.conf --key /secure/db-02.agekey --last 123
```

Без --last восстанавливается только полный снимок. Для остановки перед началом ошибочной транзакции передайте также --position с позицией события в последнем журнале. Для этого последний журнал временно расшифровывается на локальный диск. Вместо --config можно использовать --via-ssh, если настроен SSH по заданному алиасу и sudo -n rclone на исходном сервере.

Контейнер создаётся без сети, с локальным root без пароля. Не выставляйте порты. Сверьте число таблиц, строки, пользователей и разрешения. После теста удалите только его командой docker rm -fv с ID, выведенным скриптом. Для автоматической очистки сразу после теста укажите --cleanup. Повторяйте тест ежемесячно. Автоматизация первого сервера не распространяется на второй.
