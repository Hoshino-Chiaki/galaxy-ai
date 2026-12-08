CREATE TABLE IF NOT EXISTS collaboration_requirements (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 workspace_id VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
 title VARCHAR(160) NOT NULL,
 description TEXT NOT NULL,
 priority TINYINT UNSIGNED NOT NULL,
 status VARCHAR(16) CHARACTER SET ascii NOT NULL,
 position BIGINT UNSIGNED NOT NULL,
 revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
 author VARCHAR(160) NOT NULL,
 created_at BIGINT UNSIGNED NOT NULL,
 INDEX (workspace_id, priority, position)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS collaboration_milestones (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 workspace_id VARCHAR(100) COLLATE utf8mb4_bin NOT NULL,
 requirement_id CHAR(36) CHARACTER SET ascii NULL,
 title VARCHAR(160) NOT NULL,
 description TEXT NOT NULL,
 status VARCHAR(16) CHARACTER SET ascii NOT NULL,
 planned_date DATE NOT NULL,
 actual_date DATE NULL,
 owner VARCHAR(80) NOT NULL DEFAULT '',
 author VARCHAR(160) NOT NULL,
 revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
 date_on_axis DATE AS (COALESCE(actual_date, planned_date)) STORED,
 INDEX (workspace_id, date_on_axis, id),
 INDEX (workspace_id, requirement_id, date_on_axis),
 FOREIGN KEY (requirement_id) REFERENCES collaboration_requirements(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS collaboration_comments (
 id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
 requirement_id CHAR(36) CHARACTER SET ascii NOT NULL,
 author_id CHAR(36) CHARACTER SET ascii NOT NULL,
 author VARCHAR(160) NOT NULL,
 content TEXT NOT NULL,
 created_at BIGINT UNSIGNED NOT NULL,
 reply_to CHAR(36) CHARACTER SET ascii NULL,
 UNIQUE (reply_to),
 INDEX (requirement_id, created_at, id),
 FOREIGN KEY (requirement_id) REFERENCES collaboration_requirements(id),
 FOREIGN KEY (reply_to) REFERENCES collaboration_comments(id)
) ENGINE=InnoDB;

INSERT IGNORE INTO repository_locks(name) VALUES ('collaboration-board');
INSERT IGNORE INTO permissions(code) VALUES ('collaboration:read'), ('collaboration:comment:create'), ('collaboration:update');
INSERT IGNORE INTO role_permissions(role_code, permission_code) VALUES
 ('admin','collaboration:read'), ('admin','collaboration:comment:create'), ('admin','collaboration:update');
