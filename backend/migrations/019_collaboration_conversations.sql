CREATE TABLE IF NOT EXISTS collaboration_conversations (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 workspace_id VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
 requester_id CHAR(36) CHARACTER SET ascii NOT NULL,
 recipient_id CHAR(36) CHARACTER SET ascii NOT NULL,
 title VARCHAR(160) NOT NULL,
 input_hash CHAR(64) CHARACTER SET ascii NOT NULL,
 created_at BIGINT UNSIGNED NOT NULL,
 updated_at BIGINT UNSIGNED NOT NULL,
 last_sequence BIGINT UNSIGNED NOT NULL DEFAULT 0,
 requester_read BIGINT UNSIGNED NOT NULL DEFAULT 0,
 recipient_read BIGINT UNSIGNED NOT NULL DEFAULT 0,
 INDEX (workspace_id, requester_id, updated_at, id),
 INDEX (workspace_id, recipient_id, updated_at, id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS collaboration_conversation_tasks (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 conversation_id CHAR(36) CHARACTER SET ascii NOT NULL,
 title VARCHAR(160) NOT NULL,
 description TEXT NOT NULL,
 priority TINYINT UNSIGNED NOT NULL,
 position SMALLINT UNSIGNED NOT NULL,
 milestone_id CHAR(36) CHARACTER SET ascii NULL UNIQUE,
 revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
 progress_note TEXT NULL,
 progress_percent TINYINT UNSIGNED NOT NULL DEFAULT 0,
 updated_at BIGINT UNSIGNED NULL,
 INDEX (conversation_id, priority, position),
 FOREIGN KEY (conversation_id) REFERENCES collaboration_conversations(id),
 FOREIGN KEY (milestone_id) REFERENCES collaboration_milestones(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS collaboration_conversation_messages (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 conversation_id CHAR(36) CHARACTER SET ascii NOT NULL,
 sequence_no BIGINT UNSIGNED NOT NULL,
 author_id CHAR(36) CHARACTER SET ascii NOT NULL,
 kind VARCHAR(16) CHARACTER SET ascii NOT NULL,
 mention_mode VARCHAR(16) CHARACTER SET ascii NULL,
 content TEXT NOT NULL,
 draft JSON NULL,
 applied_at BIGINT UNSIGNED NULL,
 in_reply_to CHAR(36) CHARACTER SET ascii NULL UNIQUE,
 created_at BIGINT UNSIGNED NOT NULL,
 UNIQUE (conversation_id, sequence_no),
 FOREIGN KEY (conversation_id) REFERENCES collaboration_conversations(id),
 FOREIGN KEY (in_reply_to) REFERENCES collaboration_conversation_messages(id)
) ENGINE=InnoDB;

INSERT IGNORE INTO permissions(code) VALUES ('collaboration:request:create'), ('collaboration:progress:read');
INSERT IGNORE INTO role_permissions(role_code, permission_code) VALUES ('admin','collaboration:request:create'), ('admin','collaboration:progress:read');
