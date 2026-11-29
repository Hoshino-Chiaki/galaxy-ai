INSERT IGNORE INTO permissions(code) VALUES ('users:password:update');
INSERT IGNORE INTO role_permissions(role_code,permission_code) VALUES ('admin','users:password:update');
