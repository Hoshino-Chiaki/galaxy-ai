CREATE TABLE IF NOT EXISTS galaxy_messages (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 workspace_id VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
 kind VARCHAR(16) CHARACTER SET ascii NOT NULL,
 sender_user_id CHAR(36) CHARACTER SET ascii NOT NULL,
 recipient_user_id CHAR(36) CHARACTER SET ascii NULL,
 request_id CHAR(36) CHARACTER SET ascii NOT NULL,
 payload_hash CHAR(64) CHARACTER SET ascii NOT NULL,
 title VARCHAR(160) NOT NULL DEFAULT '',
 content MEDIUMTEXT NOT NULL,
 audience JSON NOT NULL,
 revision BIGINT NOT NULL DEFAULT 1,
 created_at_ms BIGINT NOT NULL,
 updated_at_ms BIGINT NOT NULL,
 deleted_at_ms BIGINT NULL,
 UNIQUE KEY sender_request(workspace_id,sender_user_id,request_id),
 UNIQUE KEY workspace_message(workspace_id,id),
 INDEX message_listing(workspace_id,kind,created_at_ms,id),
 FOREIGN KEY(sender_user_id) REFERENCES users(id),
 FOREIGN KEY(recipient_user_id) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS galaxy_message_recipients (
 workspace_id VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
 message_id CHAR(36) CHARACTER SET ascii NOT NULL,
 user_id CHAR(36) CHARACTER SET ascii NOT NULL,
 read_revision BIGINT NOT NULL DEFAULT 0,
 read_at_ms BIGINT NULL,
 PRIMARY KEY(message_id,user_id),
 INDEX recipient_mailbox(workspace_id,user_id,message_id),
 FOREIGN KEY(workspace_id,message_id) REFERENCES galaxy_messages(workspace_id,id) ON DELETE CASCADE,
 FOREIGN KEY(user_id) REFERENCES users(id)
) ENGINE=InnoDB;

INSERT IGNORE INTO permissions(code) VALUES
 ('notice:read'),('notice:create'),('notice:update'),('notice:delete'),('message:read'),('message:create');
INSERT IGNORE INTO role_permissions(role_code,permission_code) VALUES
 ('employee','notice:read'),('employee','message:read'),
 ('admin','notice:read'),('admin','notice:create'),('admin','notice:update'),('admin','notice:delete'),
 ('admin','message:read'),('admin','message:create');
