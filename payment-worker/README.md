# Worker nhận tiền: email Timo → sổ giao dịch → webhook về website

Email ngân hàng tới Cloudflare → Worker **chuyển tiếp mọi thư về Gmail của bạn trước**, rồi mới xử lý thư
báo số dư: kiểm tra chữ ký DKIM của `timo.vn`, người nhận, tên chủ tài khoản, chống trùng, ghi vào D1 và
gửi webhook có chữ ký Ed25519 về website. Không cần cài thư viện nào.

## Đưa lên Cloudflare (làm một lần)

Cần: Node 22 trở lên, tên miền đang dùng DNS của Cloudflare. **Bật Email Routing sẽ thay bản ghi MX**, nên
tên miền đó không được đang dùng hộp thư ở nơi khác.

```bash
cd payment-worker
```
```bash
npx wrangler login
```
```bash
npx wrangler d1 create bank-payments
```
Chép `database_id` vừa in ra vào `wrangler.toml`, rồi tạo bảng:
```bash
npm run db
```
Tạo cặp khóa. Dòng đầu dành cho Worker, dòng thứ hai dành cho website:
```bash
npm run keys
```
Nhập từng giá trị (lệnh sẽ hỏi, không lưu vào mã nguồn):

| Lệnh | Giá trị |
|---|---|
| `npx wrangler secret put SIGNING_KEY` | dòng `SIGNING_KEY` vừa tạo |
| `npx wrangler secret put FORWARD_TO` | Gmail của bạn |
| `npx wrangler secret put RECIPIENT` | địa chỉ Timo sẽ gửi tới, ví dụ `tb-7k3m@tenmien.com` (nên khó đoán) |
| `npx wrangler secret put OWNER_NAME` | tên chủ tài khoản như trong lời chào của thư |
| `npx wrangler secret put STATUS_TOKEN` | một chuỗi ngẫu nhiên dài, để xem trạng thái |

```bash
npm run deploy
```

## Email Routing (bảng điều khiển Cloudflare → tên miền → Email)

1. Bật **Email Routing**.
2. **Destination addresses:** thêm Gmail của bạn và bấm link xác nhận trong Gmail.
3. **Routing rules → Create address:** địa chỉ đúng bằng `RECIPIENT`, hành động **Send to a Worker** →
   `bank-payment-worker`.
4. Gửi thử một thư thường tới địa chỉ đó. Thư phải xuất hiện trong Gmail.
5. **Sau khi bước 4 chạy được** mới đổi email ở Timo. Thư xác nhận và OTP cũng sẽ về Gmail qua Worker.
6. Bật xác thực hai lớp cho Cloudflare và Gmail: ai vào được Cloudflare có thể đọc thư gửi tới địa chỉ này.

## Website (xuongphimai.com)

1. Đặt biến môi trường `BANK_WEBHOOK_PUBLIC_KEY` (dòng thứ hai của `npm run keys`) rồi khởi động lại.
2. Admin → Cài đặt → Ví: số tài khoản, tên chủ tài khoản, các hạn mức. **Giữ "Tự duyệt" tắt.**
3. Website phải truy cập được từ internet qua https ở đúng địa chỉ trong `src/sites.js`.

## Lộ trình bật dần

1. Chuyển thử vài khoản nhỏ. Admin → Nạp tiền phải hiện khoản đó; duyệt tay.
2. Đối soát với sao kê khoảng 2 tuần.
3. Bật tự duyệt với mức thấp.

Khoản đầu tiên Worker nhận luôn chờ duyệt, vì chưa có số dư trước đó để nối.

## Thêm hoặc bớt website

Sửa `src/sites.js` (`id`, `prefix` riêng, `webhook`) rồi `npm run deploy`. Website mới đặt `wallet.bankSiteId`
và `wallet.refPrefix` trùng với dòng đó, và dùng cùng `BANK_WEBHOOK_PUBLIC_KEY`. Website khác source chỉ cần:
kiểm tra chữ ký trên `<timestamp>.<id>.<body>` (header `x-bank-timestamp`, `x-bank-signature`), chỉ xử lý
mỗi `id` một lần, trả 200 sau khi đã lưu.

## Theo dõi

```bash
curl -H "Authorization: Bearer <STATUS_TOKEN>" https://bank-payment-worker.<tai-khoan>.workers.dev/status
```
```bash
npx wrangler tail
```
Xem ngay trong Admin → Ngân hàng: đặt `BANK_WORKER_URL` (địa chỉ `https://bank-payment-worker.<tai-khoan>.workers.dev`)
và `BANK_WORKER_TOKEN` (chính là `STATUS_TOKEN`) cho website. Muốn được báo tin, đặt webhook Slack hoặc Discord:
secret `ALERT_URL` cho Worker (thư bị cách ly, webhook bỏ cuộc) và `BANK_ALERT_WEBHOOK` cho website (khoản chờ duyệt).

`quarantined` là thư bị cách ly: `unknown_template` (Timo đổi mẫu), `dkim_*` (chữ ký sai),
`wrong_recipient`, `wrong_owner`. Thư gốc nằm trong bảng `mails`, tự xóa sau 90 ngày. `delivery = failed`
là webhook gửi không được sau khoảng 9 giờ; bấm "Gửi lại" trong Admin → Ngân hàng.

## Giới hạn đã biết

- Mẫu thư **tiền ra** đang giả định là "vừa giảm …". Hãy kiểm tra với một thư thật; nếu khác, chuỗi số dư
  sẽ lệch và khoản tiếp theo chờ duyệt.
- Chưa đo thời gian CPU trên gói miễn phí của Cloudflare. Xem `wrangler tail` sau thư thật đầu tiên.

## Test

```bash
npm test
```
