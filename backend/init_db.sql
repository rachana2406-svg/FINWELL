-- ============================================================
-- Credit Default Risk DB — Initialization Script
-- Run: mysql -u root -p < backend/init_db.sql
-- ============================================================

CREATE DATABASE IF NOT EXISTS credit_risk_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE credit_risk_db;

-- ─────────────────────────────────────────────
-- TABLE: users  (bank employees)
-- ─────────────────────────────────────────────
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

-- ─────────────────────────────────────────────
-- TABLE: applications  (customer loan records)
-- ─────────────────────────────────────────────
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

-- ─────────────────────────────────────────────
-- TABLE: predictions
-- ─────────────────────────────────────────────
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

-- ─────────────────────────────────────────────
-- TABLE: audit_log
-- ─────────────────────────────────────────────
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

-- ─────────────────────────────────────────────
-- SEED: create initial users via setup_db.py or the Admin Users API
-- (Do not store plaintext passwords or default hashes in SQL scripts.)
-- ─────────────────────────────────────────────
