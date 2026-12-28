WITH local_threads AS (
    SELECT id, rollout_path, coalesce(nullif(name, ''), title) AS title
    FROM desktop.threads
    WHERE archived = 0 AND coalesce(agent_role, '') = ''
      AND coalesce(source, '') NOT LIKE '{"subagent":%'
)
SELECT p.id, t.turn_id AS turn, t.client_turn_id AS client_turn, t.status,
       p.rollout_path AS path, p.title, i.item_type AS item,
       coalesce(i.completed_at_ms, i.created_at_ms, t.started_at * 1000) AS activity_at,
       coalesce(t.completed_at * 1000, 0) AS completed_at,
       i.completed_at_ms IS NOT NULL AS item_complete,
       CASE WHEN i.item_type = 'commandExecution' THEN json_extract(i.item_json, '$.commandActions[0].type') END AS command_action,
       CASE WHEN i.item_type IN ('mcpToolCall', 'dynamicToolCall') THEN json_extract(i.item_json, '$.tool') END AS tool_name,
       CASE WHEN t.status = 'completed' THEN (
           SELECT answer FROM (
               SELECT substr(json_extract(reply.item_json, '$.text'), 1, 2048) AS answer,
                      reply.item_id = t.final_agent_item_id AS preferred,
                      reply.rollout_ordinal
               FROM thread_items reply
               WHERE reply.thread_id = p.id AND reply.turn_id = t.turn_id
                 AND reply.item_type = 'agentMessage'
                 AND (reply.item_id = t.final_agent_item_id OR json_extract(reply.item_json, '$.phase') = 'final_answer')
           ) ORDER BY preferred DESC, rollout_ordinal DESC LIMIT 1
       ) WHEN i.item_type = 'reasoning' THEN
           coalesce(json_extract(i.item_json, '$.summary[#-1].text'),
                    CASE WHEN json_type(i.item_json, '$.summary[#-1]') = 'text'
                         THEN json_extract(i.item_json, '$.summary[#-1]') END)
       END AS detail
FROM local_threads p
JOIN thread_turns t ON t.thread_id = p.id AND t.turn_id = (
    SELECT turn_id FROM thread_turns WHERE thread_id = p.id ORDER BY rollout_ordinal DESC LIMIT 1
)
LEFT JOIN thread_items i ON i.thread_id = p.id AND i.turn_id = t.turn_id AND i.item_id = (
    SELECT item_id FROM thread_items
    WHERE thread_id = p.id AND turn_id = t.turn_id AND (
        item_type IN ('commandExecution','fileChange','webSearch','mcpToolCall','dynamicToolCall',
                      'agentMessage','plan','imageView','imageGeneration','collabToolCall','contextCompaction')
        OR (item_type = 'reasoning' AND json_array_length(item_json, '$.summary') > 0)
    )
    ORDER BY CASE WHEN completed_at_ms IS NULL AND item_type IN
        ('commandExecution','fileChange','webSearch','mcpToolCall','dynamicToolCall') THEN 0 ELSE 1 END,
        rollout_ordinal DESC LIMIT 1
) AND t.status = 'inProgress';
