CREATE TABLE IF NOT EXISTS meituan_connections (record_id VARCHAR(191) COLLATE utf8mb4_bin PRIMARY KEY, payload JSON NOT NULL) ENGINE=InnoDB;
INSERT IGNORE INTO repository_locks(name) VALUES ('meituan');
INSERT IGNORE INTO permissions(code) VALUES ('meituan:configure');
INSERT IGNORE INTO role_permissions(role_code,permission_code) VALUES ('admin','meituan:configure'),('employee','meituan:configure');
