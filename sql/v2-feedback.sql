-- ACR chatbot v2 — internal answer feedback (UAT "Not a good answer" button). Safe to re-run.
-- Run on the server's local chatbot DB:
--   sudo podman exec -i n8n-postgres psql -v ON_ERROR_STOP=1 -U acr_chatbot -d acr_chatbot < sql/v2-feedback.sql
-- msg_id = the chat workflow's n8n execution id, returned to the widget with each reply.
ALTER TABLE chat_logs ADD COLUMN IF NOT EXISTS msg_id        text;
ALTER TABLE chat_logs ADD COLUMN IF NOT EXISTS feedback_note text;
ALTER TABLE chat_logs ADD COLUMN IF NOT EXISTS feedback_at   timestamptz;
CREATE UNIQUE INDEX IF NOT EXISTS chat_logs_msg_id ON chat_logs (msg_id) WHERE msg_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS chat_logs_feedback ON chat_logs (feedback_at DESC) WHERE feedback IS NOT NULL;
COMMENT ON COLUMN chat_logs.feedback IS '-1 = internal reviewer flagged the answer (UAT feedback button); feeds tools/eval_v2.py --from-feedback';
