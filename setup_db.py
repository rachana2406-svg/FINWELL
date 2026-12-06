"""
setup_db.py — Run this ONCE to create the database and tables for the single-user Risk Advisor app.

Usage:
    python setup_db.py --password YOUR_MYSQL_PASSWORD
    python setup_db.py --host 127.0.0.1 --user root

It will:
  1. Create the 'credit_risk_db' database
  2. Create all 4 tables (users, applications, predictions, audit_log)
  3. The local app creates its one Risk Advisor session automatically on first launch
"""

import argparse
import getpass
import os
import secrets
import sys

try:
    import pymysql
    from dotenv import load_dotenv
except ImportError as e:
    print(f"Missing package: {e}\nRun: pip install pymysql passlib[bcrypt] python-dotenv")
    sys.exit(1)

load_dotenv()

parser = argparse.ArgumentParser()
parser.add_argument("--host",     default=os.getenv("MYSQL_HOST", "localhost"))
parser.add_argument("--port",     type=int, default=int(os.getenv("MYSQL_PORT", "3306")))
parser.add_argument("--user",     default=os.getenv("MYSQL_USER", "root"))
parser.add_argument("--password", default=os.getenv("MYSQL_PASSWORD"))
args = parser.parse_args()

mysql_password = args.password
if not mysql_password:
    mysql_password = getpass.getpass(f"Enter MySQL password for {args.user}@{args.host}: ")

print(f"Connecting to MySQL at {args.host}:{args.port} as {args.user}...")
try:
    conn = pymysql.connect(
        host=args.host, port=args.port,
        user=args.user, password=mysql_password,
        charset="utf8mb4"
    )
except pymysql.err.OperationalError as e:
    print(f"\n❌ Connection failed: {e}")
    print("\nTip: Run with --password YOUR_MYSQL_PASSWORD or set MYSQL_PASSWORD.")
    sys.exit(1)

cursor = conn.cursor()

SQL = """
CREATE DATABASE IF NOT EXISTS credit_risk_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE credit_risk_db;

CREATE TABLE IF NOT EXISTS users (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    username      VARCHAR(50)  UNIQUE NOT NULL,
    full_name     VARCHAR(100),
    email         VARCHAR(100) UNIQUE NOT NULL,
    hashed_pw     VARCHAR(255) NOT NULL,
    role          ENUM('admin','analyst') DEFAULT 'analyst',
    is_active     BOOLEAN DEFAULT TRUE,
    token_version INT NOT NULL DEFAULT 1,
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS applications (
    id                  INT AUTO_INCREMENT PRIMARY KEY,
    customer_ref        VARCHAR(50) UNIQUE NOT NULL,
    ext_source_2        FLOAT,
    ext_source_3        FLOAT,
    amt_credit          FLOAT,
    amt_annuity         FLOAT,
    amt_income_total    FLOAT,
    days_birth          FLOAT,
    days_employed       FLOAT,
    days_id_publish     FLOAT,
    region_rating       INT,
    cnt_fam_members     INT,
    code_gender         VARCHAR(5),
    education_type      VARCHAR(100),
    status              ENUM('pending','approved','rejected','review') DEFAULT 'pending',
    is_active           BOOLEAN DEFAULT TRUE,
    created_by          INT,
    created_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at          DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS predictions (
    id                   INT AUTO_INCREMENT PRIMARY KEY,
    application_id       INT,
    default_probability  FLOAT NOT NULL,
    threshold_used       FLOAT NOT NULL,
    prediction           TINYINT NOT NULL,
    result_text          VARCHAR(255),
    cost_at_threshold    FLOAT,
    predicted_by         INT,
    predicted_at         DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE,
    FOREIGN KEY (predicted_by)   REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT,
    action      ENUM('CREATE','READ','UPDATE','DELETE','LOGIN','LOGOUT') NOT NULL,
    entity      VARCHAR(50),
    entity_id   INT,
    details     JSON,
    timestamp   DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);
"""

for statement in SQL.strip().split(";"):
    stmt = statement.strip()
    if stmt:
        cursor.execute(stmt)

conn.commit()
cursor.close()
conn.close()

# Update .env only if it does not already exist
from urllib.parse import quote_plus
env_path = os.path.join(os.path.dirname(__file__), ".env")
if not os.path.exists(env_path):
    with open(env_path, "w") as f:
        encoded_pw = quote_plus(mysql_password)
        f.write(f"DATABASE_URL=mysql+pymysql://{args.user}:{encoded_pw}@{args.host}:{args.port}/credit_risk_db\n")
        f.write(f"SECRET_KEY={secrets.token_urlsafe(48)}\n")
        f.write("CORS_ORIGINS=http://localhost:5500,http://127.0.0.1:5500\n")
        f.write("ENVIRONMENT=development\n")
    print("\n✅ Created .env with generated SECRET_KEY.")
else:
    print("\nℹ️  Existing .env preserved.")

print("\n✅ Database initialized successfully! The single Risk Advisor identity will be created automatically when the local app starts.")
print("   Database: credit_risk_db")
print("   Tables:   users, applications, predictions, audit_log")
print("\nNext: python -m uvicorn main:app --reload --port 8000")
print("Then: serve frontend/ over HTTP (e.g. http://localhost:5500/index.html)")
