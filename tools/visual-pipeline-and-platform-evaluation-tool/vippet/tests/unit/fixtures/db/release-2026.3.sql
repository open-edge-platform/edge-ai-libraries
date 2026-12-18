-- SPDX-FileCopyrightText: (C) 2026 Intel Corporation
-- SPDX-License-Identifier: Apache-2.0
--
-- ViPPET database created by release-2026.3.0 (DB_SCHEMA_VERSION = 3) with
-- seeding disabled, plus hand-written rows covering every table. Used by
-- tests/unit/db_migrations_test.py to test adopting pre-Alembic databases.
-- See docs/user-guide/developer-guide/contributing/database-migrations.md.
BEGIN TRANSACTION;
CREATE TABLE benchmark_suite_runs (
	id INTEGER NOT NULL,
	suite_id INTEGER NOT NULL,
	score_total FLOAT,
	score_performance FLOAT,
	score_efficiency FLOAT,
	start_time BIGINT,
	execution_time BIGINT,
	job_id VARCHAR(36) NOT NULL,
	status VARCHAR(20) NOT NULL,
	total_test_cases INTEGER NOT NULL,
	passed_test_cases INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(suite_id) REFERENCES benchmark_suites (id) ON DELETE CASCADE,
	UNIQUE (job_id)
);
INSERT INTO "benchmark_suite_runs" VALUES(1,1,81.5,90.0,73.0,1790000000000,60000,'00000000-0000-0000-0000-000000000001','completed',1,1);
CREATE TABLE benchmark_suites (
	id INTEGER NOT NULL,
	slug VARCHAR(255) NOT NULL,
	name VARCHAR(255) NOT NULL,
	description TEXT NOT NULL,
	created_at DATETIME NOT NULL,
	last_run_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (slug)
);
INSERT INTO "benchmark_suites" VALUES(1,'smart-nvr','Smart NVR','Fixture suite','2026-10-01 12:00:00.000000','2026-10-01 12:00:00.000000');
CREATE TABLE benchmark_test_case_runs (
	id INTEGER NOT NULL,
	test_case_id INTEGER NOT NULL,
	workload_run_id INTEGER NOT NULL,
	start_time BIGINT,
	execution_time BIGINT,
	total_fps FLOAT,
	per_stream_fps FLOAT,
	cpu_usage FLOAT,
	gpu_usage FLOAT,
	npu_usage FLOAT,
	media_usage FLOAT,
	memory_usage FLOAT,
	power_usage FLOAT,
	latency_avg_ms FLOAT,
	latency_avg_stddev_ms FLOAT,
	latency_max_ms FLOAT,
	latency_max_stddev_ms FLOAT,
	latency_min_ms FLOAT,
	latency_min_stddev_ms FLOAT,
	score_total FLOAT,
	score_performance FLOAT,
	score_efficiency FLOAT,
	metrics TEXT,
	job_id VARCHAR(36) NOT NULL,
	status VARCHAR(20) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(test_case_id) REFERENCES benchmark_test_cases (id) ON DELETE CASCADE,
	FOREIGN KEY(workload_run_id) REFERENCES benchmark_workload_runs (id) ON DELETE CASCADE,
	UNIQUE (job_id)
);
INSERT INTO "benchmark_test_case_runs" VALUES(1,1,1,1790000000000,60000,120.0,30.0,55.5,10.0,0.0,5.0,42.0,35.0,33.3,1.1,40.0,2.2,25.0,0.5,81.5,90.0,73.0,'{"fps": [30.0, 30.1]}','00000000-0000-0000-0000-000000000002','passed');
CREATE TABLE benchmark_test_cases (
	id INTEGER NOT NULL,
	workload_id INTEGER NOT NULL,
	variant_id VARCHAR(255) NOT NULL,
	streams INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(workload_id) REFERENCES benchmark_workloads (id) ON DELETE CASCADE
);
INSERT INTO "benchmark_test_cases" VALUES(1,1,'cpu',4);
CREATE TABLE benchmark_workload_runs (
	id INTEGER NOT NULL,
	workload_id INTEGER NOT NULL,
	suite_run_id INTEGER NOT NULL,
	score_total FLOAT,
	score_performance FLOAT,
	score_efficiency FLOAT,
	start_time BIGINT,
	execution_time BIGINT,
	status VARCHAR(20) NOT NULL,
	total_test_cases INTEGER NOT NULL,
	passed_test_cases INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(workload_id) REFERENCES benchmark_workloads (id) ON DELETE CASCADE,
	FOREIGN KEY(suite_run_id) REFERENCES benchmark_suite_runs (id) ON DELETE CASCADE
);
INSERT INTO "benchmark_workload_runs" VALUES(1,1,1,81.5,90.0,73.0,1790000000000,60000,'completed',1,1);
CREATE TABLE benchmark_workloads (
	id INTEGER NOT NULL,
	suite_id INTEGER NOT NULL,
	pipeline_id VARCHAR(255) NOT NULL,
	variants VARCHAR(255) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(suite_id) REFERENCES benchmark_suites (id) ON DELETE CASCADE
);
INSERT INTO "benchmark_workloads" VALUES(1,1,'smart-nvr-pipeline','cpu');
CREATE TABLE metadata (
	id INTEGER NOT NULL,
	db_schema_version INTEGER NOT NULL,
	PRIMARY KEY (id)
);
INSERT INTO "metadata" VALUES(1,3);
CREATE TABLE model_variants (
	id INTEGER NOT NULL,
	model_id INTEGER NOT NULL,
	name VARCHAR(255) NOT NULL,
	display_name VARCHAR(255) NOT NULL,
	precision VARCHAR(20) NOT NULL,
	model_path VARCHAR(500) NOT NULL,
	model_proc VARCHAR(500),
	installed BOOLEAN NOT NULL,
	installed_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uq_model_variant_key UNIQUE (model_id, precision, model_proc),
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
);
INSERT INTO "model_variants" VALUES(1,1,'yolo11n','YOLO11n (FP16)','FP16','public/yolo11n/FP16/yolo11n.xml',NULL,1,'2026-10-01 12:00:00.000000');
INSERT INTO "model_variants" VALUES(2,2,'my-custom-detector','My custom detector (FP32)','FP32','custom/my/FP32/model.xml','custom/my/proc.json',1,'2026-10-01 12:00:00.000000');
INSERT INTO "model_variants" VALUES(3,2,'my-custom-detector','My custom detector (INT8)','INT8','custom/my/INT8/model.xml','custom/my/proc.json',0,NULL);
CREATE TABLE models (
	id INTEGER NOT NULL,
	name VARCHAR(255) NOT NULL,
	display_name VARCHAR(255) NOT NULL,
	description VARCHAR(200),
	category VARCHAR(50),
	source VARCHAR(50) NOT NULL,
	hub VARCHAR(50) NOT NULL,
	unsupported_devices VARCHAR(255),
	link VARCHAR(500),
	gated VARCHAR(10),
	is_custom BOOLEAN NOT NULL,
	install_status VARCHAR(20) NOT NULL,
	installed_at DATETIME,
	download_request JSON,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
);
INSERT INTO "models" VALUES(1,'yolo11n','YOLO11n','Seeded catalog model','detection','ultralytics','ultralytics',NULL,'https://docs.ultralytics.com','false',0,'installed','2026-10-01 12:00:00.000000',NULL,'2026-10-01 12:00:00.000000');
INSERT INTO "models" VALUES(2,'my-custom-detector','My custom detector','Custom model','detection','huggingface','huggingface','NPU',NULL,'manual',1,'installed','2026-10-01 12:00:00.000000','{"hub": "huggingface", "name": "acme/my-custom-detector"}','2026-10-01 12:00:00.000000');
CREATE INDEX ix_benchmark_workloads_suite_id ON benchmark_workloads (suite_id);
CREATE INDEX ix_benchmark_suite_runs_suite_id ON benchmark_suite_runs (suite_id);
CREATE INDEX ix_model_variants_name ON model_variants (name);
CREATE INDEX ix_model_variants_model_id ON model_variants (model_id);
CREATE INDEX ix_benchmark_test_cases_workload_id ON benchmark_test_cases (workload_id);
CREATE INDEX ix_benchmark_workload_runs_workload_id ON benchmark_workload_runs (workload_id);
CREATE INDEX ix_benchmark_workload_runs_suite_run_id ON benchmark_workload_runs (suite_run_id);
CREATE INDEX ix_benchmark_test_case_runs_test_case_id ON benchmark_test_case_runs (test_case_id);
CREATE INDEX ix_benchmark_test_case_runs_workload_run_id ON benchmark_test_case_runs (workload_run_id);
COMMIT;
