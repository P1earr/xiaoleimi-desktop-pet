using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public sealed class PetDesktopActivity : IDisposable
{
    public sealed class Snapshot
    {
        public string ThreadId, TurnId, ClientTurnId, Status, TranscriptPath, Title;
        public string ItemType, PublicSummary, CommandAction, ToolName, FinalReply;
        public long StartedAt, ActivityAt, CompletedAt;
        public bool ItemCompleted;
    }

    private const int ReadOnlyUri = 0x41;
    private const int Row = 100;
    private const int Done = 101;
    private IntPtr database;

    // Use only displayable summaries and typed metadata, never reasoning content or tool arguments.
    private const string ActivityQuery = @"
        WITH local_threads AS (
            SELECT id, rollout_path, coalesce(nullif(name, ''), title) AS title
            FROM desktop.threads
            WHERE archived = 0 AND coalesce(agent_role, '') = ''
            ORDER BY recency_at_ms DESC, updated_at_ms DESC LIMIT 80
        )
        SELECT p.id, t.turn_id, t.client_turn_id, t.status, p.rollout_path, p.title,
               i.item_type,
               CASE WHEN i.item_type = 'reasoning' THEN
                   coalesce(json_extract(i.item_json, '$.summary[#-1].text'),
                            CASE WHEN json_type(i.item_json, '$.summary[#-1]') = 'text'
                                 THEN json_extract(i.item_json, '$.summary[#-1]') END)
               END,
               CASE WHEN i.item_type = 'commandExecution' THEN json_extract(i.item_json, '$.commandActions[0].type') END,
               CASE WHEN i.item_type IN ('mcpToolCall','dynamicToolCall') THEN json_extract(i.item_json, '$.tool') END,
               t.started_at * 1000, coalesce(i.completed_at_ms, i.created_at_ms, t.started_at * 1000),
               i.completed_at_ms IS NOT NULL, coalesce(t.completed_at * 1000, 0),
               CASE WHEN t.status = 'completed' THEN (
                   SELECT substr(json_extract(reply.item_json, '$.text'), 1, 2048)
                   FROM thread_items reply
                   WHERE reply.thread_id = p.id AND reply.turn_id = t.turn_id
                     AND reply.item_type = 'agentMessage'
                     AND (reply.item_id = t.final_agent_item_id OR json_extract(reply.item_json, '$.phase') = 'final_answer')
                   ORDER BY (reply.item_id = t.final_agent_item_id) DESC, reply.rollout_ordinal DESC LIMIT 1
               ) END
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
        ) AND t.status = 'inProgress'";

    public PetDesktopActivity(string historyPath, string indexPath)
    {
        int result = sqlite3_open_v2(Utf8(historyPath), out database, ReadOnlyUri, IntPtr.Zero);
        try
        {
            Check(result == 0);
            IntPtr statement = Prepare("ATTACH DATABASE ?1 AS desktop");
            try
            {
                Bind(statement, 1, new Uri(indexPath).AbsoluteUri + "?mode=ro");
                Check(sqlite3_step(statement) == Done);
            }
            finally { sqlite3_finalize(statement); }
        }
        catch { Dispose(); throw; }
    }

    public Snapshot[] Read()
    {
        IntPtr statement = Prepare(ActivityQuery);
        try
        {
            var rows = new List<Snapshot>();
            int result;
            while ((result = sqlite3_step(statement)) == Row)
            {
                rows.Add(new Snapshot {
                    ThreadId = Text(statement, 0), TurnId = Text(statement, 1), ClientTurnId = Text(statement, 2),
                    Status = Text(statement, 3), TranscriptPath = Text(statement, 4), Title = Text(statement, 5),
                    ItemType = Text(statement, 6), PublicSummary = Text(statement, 7), CommandAction = Text(statement, 8),
                    ToolName = Text(statement, 9), StartedAt = sqlite3_column_int64(statement, 10),
                    ActivityAt = sqlite3_column_int64(statement, 11), ItemCompleted = sqlite3_column_int64(statement, 12) != 0,
                    CompletedAt = sqlite3_column_int64(statement, 13), FinalReply = Text(statement, 14)
                });
            }
            Check(result == Done);
            return rows.ToArray();
        }
        finally { sqlite3_finalize(statement); }
    }

    private IntPtr Prepare(string sql)
    {
        IntPtr statement;
        Check(sqlite3_prepare_v2(database, Utf8(sql), -1, out statement, IntPtr.Zero) == 0);
        return statement;
    }

    private static byte[] Utf8(string value) { return Encoding.UTF8.GetBytes(value + "\0"); }

    private static void Bind(IntPtr statement, int index, string value)
    {
        byte[] bytes = Utf8(value);
        Check(sqlite3_bind_text(statement, index, bytes, bytes.Length - 1, new IntPtr(-1)) == 0);
    }

    private static string Text(IntPtr statement, int index)
    {
        IntPtr address = sqlite3_column_text(statement, index);
        if (address == IntPtr.Zero) return null;
        var bytes = new byte[sqlite3_column_bytes(statement, index)];
        Marshal.Copy(address, bytes, 0, bytes.Length);
        return Encoding.UTF8.GetString(bytes);
    }

    private static void Check(bool success)
    {
        if (!success) throw new InvalidOperationException("The local Codex activity database is unavailable or incompatible.");
    }

    public void Dispose()
    {
        if (database == IntPtr.Zero) return;
        sqlite3_close(database);
        database = IntPtr.Zero;
    }

    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_open_v2(byte[] filename, out IntPtr database, int flags, IntPtr vfs);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_prepare_v2(IntPtr database, byte[] sql, int size, out IntPtr statement, IntPtr tail);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_bind_text(IntPtr statement, int index, byte[] value, int size, IntPtr destructor);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_step(IntPtr statement);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_finalize(IntPtr statement);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_close(IntPtr database);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern IntPtr sqlite3_column_text(IntPtr statement, int index);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern int sqlite3_column_bytes(IntPtr statement, int index);
    [DllImport("winsqlite3.dll", CallingConvention = CallingConvention.Cdecl)]
    private static extern long sqlite3_column_int64(IntPtr statement, int index);
}
