INSERT IGNORE INTO permissions(code) VALUES ('meituan:report:read'),('meituan:order:read');
INSERT IGNORE INTO role_permissions(role_code,permission_code) VALUES
('admin','meituan:report:read'),('employee','meituan:report:read'),
('admin','meituan:order:read'),('employee','meituan:order:read');
