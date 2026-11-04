-- Markdown の pipe table を読むための補助
-- - render-markdown の custom handler として、表を wrap の影響を受けない virt_lines で描く
--   （元の行は conceal_lines で隠し、カーソルが乗った行だけ生表示になる）
-- - カーソル行を「見出し / 値」の縦並びで float に表示する
local M = {}

local ns = vim.api.nvim_create_namespace("markdown_table_record")
local dw = vim.fn.strdisplaywidth

local HL_HEAD = "RenderMarkdownTableHead"
local HL_ROW = "RenderMarkdownTableRow"
local HL_BORDER = "RenderMarkdownTableRow"

-- 表の解析 -----------------------------------------------------------------

local function cell_texts(bufnr, row_node)
	local cells = {}
	for child in row_node:iter_children() do
		if child:type() == "pipe_table_cell" then
			local text = vim.treesitter.get_node_text(child, bufnr)
			cells[#cells + 1] = vim.trim(text):gsub("\\|", "|")
		end
	end
	return cells
end

local function alignments(bufnr, delimiter_node)
	local result = {}
	for child in delimiter_node:iter_children() do
		if child:type() == "pipe_table_delimiter_cell" then
			local text = vim.trim(vim.treesitter.get_node_text(child, bufnr))
			local left, right = text:sub(1, 1) == ":", text:sub(-1) == ":"
			result[#result + 1] = (left and right) and "center" or (right and "right" or "left")
		end
	end
	return result
end

-- 表を { header, header_line, align, delimiter_line, rows = { { line, cells } } } にする
local function parse_table(bufnr, table_node)
	local result = { header = {}, align = {}, rows = {} }
	for child in table_node:iter_children() do
		local t = child:type()
		local line = child:range()
		if t == "pipe_table_header" then
			result.header = cell_texts(bufnr, child)
			result.header_line = line
		elseif t == "pipe_table_delimiter_row" then
			result.align = alignments(bufnr, child)
			result.delimiter_line = line
		elseif t == "pipe_table_row" then
			result.rows[#result.rows + 1] = { line = line, cells = cell_texts(bufnr, child) }
		end
	end
	return result
end

local function get_table_node(bufnr, row)
	local parser = vim.treesitter.get_parser(bufnr, "markdown", { error = false })
	if not parser then
		return nil
	end
	parser:parse({ row, row + 1 })

	local line = vim.api.nvim_buf_get_lines(bufnr, row, row + 1, false)[1] or ""
	local col = (line:find("%S") or 1) - 1
	local node = vim.treesitter.get_node({ bufnr = bufnr, pos = { row, col }, lang = "markdown" })
	while node do
		if node:type() == "pipe_table" then
			return node
		end
		node = node:parent()
	end
	return nil
end

-- 表の描画 -----------------------------------------------------------------

-- インラインの装飾記号を外して、表示する文字だけにする
local function plain(text)
	return (
		text:gsub("%[(.-)%]%b()", "%1")
			:gsub("%*%*(.-)%*%*", "%1")
			:gsub("__(.-)__", "%1")
			:gsub("`([^`]*)`", "%1")
	)
end

-- 表示幅 width で折り返す。半角英数字の連続は 1 語として扱い、語の途中では切らない
local function wrap_text(text, width)
	local tokens = {}
	for _, ch in ipairs(vim.fn.split(text, "\\zs")) do
		local last = tokens[#tokens]
		if ch:match("^[%w%p]$") and last and last:match("^[%w%p]+$") then
			tokens[#tokens] = last .. ch
		else
			tokens[#tokens + 1] = ch
		end
	end

	local lines, cur, cur_w = {}, "", 0
	local function flush()
		lines[#lines + 1] = (cur:gsub("%s+$", ""))
		cur, cur_w = "", 0
	end
	local function push(piece, w)
		if cur_w + w > width and cur ~= "" then
			flush()
			if piece == " " then
				return
			end
		end
		cur, cur_w = cur .. piece, cur_w + w
	end

	for _, tok in ipairs(tokens) do
		local w = dw(tok)
		if w > width then
			for _, ch in ipairs(vim.fn.split(tok, "\\zs")) do
				push(ch, dw(ch))
			end
		else
			push(tok, w)
		end
	end
	flush()
	return lines
end

-- 列幅の合計を budget に収める。狭い列はそのまま残し、広い列を同じ上限で削る
local function fit_widths(natural, budget)
	local total = 0
	for _, w in ipairs(natural) do
		total = total + w
	end
	if total <= budget then
		return natural
	end

	local sorted = vim.deepcopy(natural)
	table.sort(sorted)
	local remaining, n, cap = budget, #sorted, 1
	for i, w in ipairs(sorted) do
		local share = math.floor(remaining / (n - i + 1))
		if w > share then
			cap = math.max(share, 1)
			break
		end
		remaining = remaining - w
	end

	local result = {}
	for i, w in ipairs(natural) do
		result[i] = math.min(w, cap)
	end
	return result
end

local function pad(text, width, align)
	local space = width - dw(text)
	if align == "right" then
		return string.rep(" ", space) .. text
	elseif align == "center" then
		local left = math.floor(space / 2)
		return string.rep(" ", left) .. text .. string.rep(" ", space - left)
	end
	return text .. string.rep(" ", space)
end

local function border_line(indent, widths, left, mid, right)
	local parts = {}
	for i, w in ipairs(widths) do
		parts[i] = string.rep("─", w + 2)
	end
	return { { indent .. left .. table.concat(parts, mid) .. right, HL_BORDER } }
end

-- 1 レコードを、セル内で折り返した複数の virt line にする
local function record_lines(indent, cells, widths, align, hl)
	local wrapped, height = {}, 1
	for i, w in ipairs(widths) do
		wrapped[i] = wrap_text(plain(cells[i] or ""), w)
		height = math.max(height, #wrapped[i])
	end

	local lines = {}
	for l = 1, height do
		local line = { { indent .. "│", HL_BORDER } }
		for i, w in ipairs(widths) do
			line[#line + 1] = { " " .. pad(wrapped[i][l] or "", w, align[i]) .. " ", hl }
			line[#line + 1] = { "│", HL_BORDER }
		end
		lines[#lines + 1] = line
	end
	return lines, height > 1
end

local function render_table(tbl, indent_width, avail)
	local count = #tbl.header
	for _, r in ipairs(tbl.rows) do
		count = math.max(count, #r.cells)
	end

	local natural = {}
	for i = 1, count do
		local w = dw(plain(tbl.header[i] or ""))
		for _, r in ipairs(tbl.rows) do
			w = math.max(w, dw(plain(r.cells[i] or "")))
		end
		natural[i] = math.max(w, 1)
	end
	-- 罫線と左右の余白で 1 列あたり 3、右端の罫線で 1 を使う
	local widths = fit_widths(natural, avail - indent_width - (3 * count + 1))

	local indent = string.rep(" ", indent_width)
	local body, any_wrapped = {}, false
	for i, r in ipairs(tbl.rows) do
		local lines, wrapped = record_lines(indent, r.cells, widths, tbl.align, HL_ROW)
		any_wrapped = any_wrapped or wrapped
		body[i] = lines
	end

	local separator = border_line(indent, widths, "├", "┼", "┤")

	-- 元の行の順に { row, lead, body, tail } を並べる
	--   body: その行の内容、lead / tail: 前後の罫線（カーソルが乗っても残す）
	local blocks = {
		{
			row = tbl.header_line,
			lead = { border_line(indent, widths, "╭", "┬", "╮") },
			body = (record_lines(indent, tbl.header, widths, tbl.align, HL_HEAD)),
			tail = {},
		},
		{ row = tbl.delimiter_line, lead = {}, body = { separator }, tail = {} },
	}
	for i, lines in ipairs(body) do
		local tail = {}
		-- 折り返したセルがあるときは、レコードの境目が分かるように行の間にも罫線を引く
		if i < #body and any_wrapped then
			tail[1] = separator
		end
		blocks[#blocks + 1] = { row = tbl.rows[i].line, lead = {}, body = lines, tail = tail }
	end
	table.insert(blocks[#blocks].tail, border_line(indent, widths, "╰", "┴", "╯"))
	return blocks
end

local table_query
local draw_ns = vim.api.nvim_create_namespace("markdown_table_draw")
-- [buf] = { key = 描画内容の鍵, tables = { blocks, ... }, placed = 配置済みの鍵 }
local cache = {}

local function collect(buf, win)
	local avail = vim.api.nvim_win_get_width(win) - vim.fn.getwininfo(win)[1].textoff
	local key = vim.b[buf].changedtick .. ":" .. avail
	local c = cache[buf]
	if c and c.key == key then
		return c
	end

	table_query = table_query or vim.treesitter.query.parse("markdown", "(pipe_table) @table")
	local tables = {}
	local parser = vim.treesitter.get_parser(buf, "markdown", { error = false })
	if parser then
		local root = parser:parse()[1]:root()
		for _, node in table_query:iter_captures(root, buf) do
			local tbl = parse_table(buf, node)
			if tbl.header_line and tbl.delimiter_line then
				local start_row, start_col = node:range()
				local first = vim.api.nvim_buf_get_lines(buf, start_row, start_row + 1, false)[1] or ""
				tables[#tables + 1] = render_table(tbl, dw(first:sub(1, start_col)), avail)
			end
		end
	end

	c = { key = key, tables = tables }
	cache[buf] = c
	return c
end

local function clear(buf)
	vim.api.nvim_buf_clear_namespace(buf, draw_ns, 0, -1)
	if cache[buf] then
		cache[buf].placed = nil
	end
end

local function concat_lines(blocks, from, to, out)
	out = out or {}
	for i = from, to do
		vim.list_extend(out, blocks[i].lead)
		vim.list_extend(out, blocks[i].body)
		vim.list_extend(out, blocks[i].tail)
	end
	return out
end

-- 元の行は conceal_lines で隠し、描画済みの表を virt_lines で出す。
-- カーソルが表の中にあるときは、その行だけを生表示にし、表をその行の上下に分けて付ける。
-- カーソル行がそのレコードのあった位置に出るので、表に入ってもカーソルが表の下へ飛ばない
local function place(buf, win)
	local c = collect(buf, win)
	local cursor = vim.api.nvim_win_get_cursor(win)[1] - 1

	local cur_t, cur_k
	for t, blocks in ipairs(c.tables) do
		if cursor >= blocks[1].row and cursor <= blocks[#blocks].row then
			for k, b in ipairs(blocks) do
				if b.row == cursor then
					cur_t, cur_k = t, k
				end
			end
		end
	end

	local placed = c.key .. ":" .. tostring(cur_t) .. ":" .. tostring(cur_k)
	if c.placed == placed then
		return
	end
	vim.api.nvim_buf_clear_namespace(buf, draw_ns, 0, -1)
	c.placed = placed

	local function set(row, opts)
		vim.api.nvim_buf_set_extmark(buf, draw_ns, row, 0, opts)
	end

	local line_count = vim.api.nvim_buf_line_count(buf)

	-- 隠した行の並びに対応する描画を、その直後の見えている行の上に付ける。
	-- 隠した行の手前の行の下に付けると、画面より高い表へ G や検索で飛んだとき
	-- nvim がカーソルを表の後ろへ押し出すので、後ろに行が無いときだけ手前の行を使う
	local function attach(lines, next_row, prev_row)
		if #lines == 0 then
			return
		end
		if next_row < line_count then
			set(next_row, { virt_lines = lines, virt_lines_above = true })
		elseif prev_row >= 0 then
			set(prev_row, { virt_lines = lines })
		end
	end

	for t, blocks in ipairs(c.tables) do
		local first, last = blocks[1].row, blocks[#blocks].row
		local k = t == cur_t and cur_k or nil
		-- virt_lines は隠した行に付けても描かれないので、表の前後どちらにも行が無ければ 1 行目を生表示にする
		if not k and first == 0 and last + 1 >= line_count then
			k = 1
		end

		for i, b in ipairs(blocks) do
			if i ~= k then
				set(b.row, { end_row = b.row, conceal_lines = "" })
			end
		end

		if k then
			local row = blocks[k].row
			attach(vim.list_extend(concat_lines(blocks, 1, k - 1), blocks[k].lead), row, first - 1)
			attach(concat_lines(blocks, k + 1, #blocks, vim.list_extend({}, blocks[k].tail)), last + 1, row)
		else
			attach(concat_lines(blocks, 1, #blocks), last + 1, first - 1)
		end
	end
end

-- render-markdown が描画している（conceallevel > 0 の）モードのときだけ表を描く
local function refresh(buf, win)
	if not vim.api.nvim_buf_is_valid(buf) or not vim.api.nvim_win_is_valid(win) then
		return
	end
	if vim.api.nvim_win_get_buf(win) ~= buf then
		return
	end
	local mode = vim.api.nvim_get_mode().mode:sub(1, 1)
	if not mode:match("[nct]") or vim.wo[win].conceallevel == 0 then
		clear(buf)
		return
	end
	place(buf, win)
end

-- レコード表示 -------------------------------------------------------------

local function render_record(buf, tbl, index)
	local record = tbl.rows[index]
	local lines, keys = {}, {}
	local count = math.max(#tbl.header, #record.cells)
	for i = 1, count do
		local key = tbl.header[i] or ("(列 " .. i .. ")")
		local value = record.cells[i] or ""
		keys[#keys + 1] = { line = #lines, len = #key }
		lines[#lines + 1] = key
		lines[#lines + 1] = "  " .. (value ~= "" and value or "—")
		if i < count then
			lines[#lines + 1] = ""
		end
	end

	vim.bo[buf].modifiable = true
	vim.api.nvim_buf_set_lines(buf, 0, -1, false, lines)
	vim.bo[buf].modifiable = false

	vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
	for _, k in ipairs(keys) do
		vim.api.nvim_buf_set_extmark(buf, ns, k.line, 0, { end_col = k.len, hl_group = "Title" })
	end
	return #lines
end

function M.show_record()
	local src_buf = vim.api.nvim_get_current_buf()
	local src_win = vim.api.nvim_get_current_win()
	local row = vim.api.nvim_win_get_cursor(src_win)[1] - 1

	local table_node = get_table_node(src_buf, row)
	if not table_node then
		vim.notify("カーソルが表の中にありません", vim.log.levels.INFO)
		return
	end
	local tbl = parse_table(src_buf, table_node)
	if #tbl.rows == 0 then
		vim.notify("表にデータ行がありません", vim.log.levels.INFO)
		return
	end

	local index = 1
	for i, r in ipairs(tbl.rows) do
		if r.line == row then
			index = i
			break
		end
	end

	local buf = vim.api.nvim_create_buf(false, true)
	vim.bo[buf].bufhidden = "wipe"

	local width = math.min(math.max(40, math.floor(vim.o.columns * 0.6)), vim.o.columns - 4)
	local max_height = math.floor(vim.o.lines * 0.7)
	local win

	local function title()
		return string.format(" 行 %d / %d ", index, #tbl.rows)
	end

	local function draw()
		local height = math.min(render_record(buf, tbl, index), max_height)
		vim.api.nvim_win_set_config(win, {
			relative = "editor",
			row = math.floor((vim.o.lines - height) / 2) - 1,
			col = math.floor((vim.o.columns - width) / 2),
			width = width,
			height = math.max(height, 1),
			title = title(),
			footer = " n/p: 次/前の行  q: 閉じる ",
			footer_pos = "right",
		})
		vim.api.nvim_win_set_cursor(win, { 1, 0 })
		-- 元の buffer のカーソルも同じ行に合わせ、閉じたあとに位置を見失わないようにする
		vim.api.nvim_win_set_cursor(src_win, { tbl.rows[index].line + 1, 0 })
	end

	local height = math.min(render_record(buf, tbl, index), max_height)
	win = vim.api.nvim_open_win(buf, true, {
		relative = "editor",
		row = math.floor((vim.o.lines - height) / 2) - 1,
		col = math.floor((vim.o.columns - width) / 2),
		width = width,
		height = math.max(height, 1),
		style = "minimal",
		border = "rounded",
		title = title(),
	})
	vim.wo[win].wrap = true
	vim.wo[win].linebreak = true
	vim.wo[win].breakindent = true
	draw()

	local function move(delta)
		local next_index = index + delta
		if next_index >= 1 and next_index <= #tbl.rows then
			index = next_index
			draw()
		end
	end

	local opts = { buffer = buf, nowait = true, silent = true }
	vim.keymap.set("n", "q", "<cmd>close<cr>", opts)
	vim.keymap.set("n", "<Esc>", "<cmd>close<cr>", opts)
	vim.keymap.set("n", "n", function() move(1) end, opts)
	vim.keymap.set("n", "p", function() move(-1) end, opts)
end

-- setup --------------------------------------------------------------------

-- render-markdown の on.render / on.clear から呼ぶ。描画・消去のタイミングを render-markdown に揃える
function M.on_render(ctx)
	refresh(ctx.buf, ctx.win)
end

function M.on_clear(ctx)
	clear(ctx.buf)
end

function M.attach(bufnr)
	local group = vim.api.nvim_create_augroup("markdown_table_" .. bufnr, { clear = true })

	-- render-markdown の更新は debounce されるので、カーソル移動にはここで即座に追従する
	vim.api.nvim_create_autocmd("CursorMoved", {
		group = group,
		buffer = bufnr,
		callback = function()
			refresh(bufnr, vim.api.nvim_get_current_win())
		end,
		desc = "Split the drawn markdown table at the cursor row",
	})
	vim.api.nvim_create_autocmd("BufWipeout", {
		group = group,
		buffer = bufnr,
		callback = function()
			cache[bufnr] = nil
		end,
	})

	vim.keymap.set("n", "<leader>mr", M.show_record, {
		buffer = bufnr,
		desc = "Markdown table: show row as record",
	})
end

return M
