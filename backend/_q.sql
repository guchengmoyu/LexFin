select id, answer_type, latency_ms, latency_detail
from finrag.qa_message where role='assistant' order by id desc limit 4;
