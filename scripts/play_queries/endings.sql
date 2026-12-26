SELECT end_reason, count(*) AS sessions
FROM sessions
WHERE ended_at IS NOT NULL
GROUP BY end_reason
ORDER BY sessions DESC, end_reason;
