# Webhook báo tiền vào cho umbooo.com

Tài liệu cho bên viết dịch vụ đọc giao dịch ngân hàng (gọi là "bên gửi"). Website chỉ nhận webhook đã ký,
không quan tâm bên gửi lấy giao dịch bằng cách nào.

## Địa chỉ

`POST https://umbooo.com/api/payments/bank/webhook` (không cần đăng nhập, chữ ký là thứ xác thực duy nhất)

## Header

| Header | Giá trị |
|---|---|
| `content-type` | `application/json` |
| `x-bank-timestamp` | Unix time tính bằng **giây**, lệch server tối đa 300 giây |
| `x-bank-signature` | base64 của chữ ký Ed25519 trên chuỗi `<timestamp>.umbooo.<body>` |

`<body>` là đúng từng byte sẽ gửi đi. Mỗi lần gửi lại phải ký lại với timestamp mới.

## Body (JSON, tối đa 4000 byte)

```json
{"id":"FT26361000000-9f2a1c0b7d3e4a55","direction":"in","amount":50000,"balance":1250000,
 "occurredAt":1798344000,"memo":"XP7K3M9Q chuyen tien","code":"XP7K3M9Q","balanceOk":true}
```

| Trường | Bắt buộc | Quy tắc |
|---|---|---|
| `id` | có | Chuỗi 8–80 ký tự, **cố định cho mỗi giao dịch ngân hàng** (gửi lại phải trùng), dùng để chống cộng hai lần |
| `direction` | có | Phải là `"in"`. Đừng gửi tiền ra, server trả 400 |
| `amount` | có | Số nguyên dương, VND (không phải chuỗi, không phải số thực) |
| `balance` | có | Số nguyên, số dư sau giao dịch |
| `occurredAt` | có | Số nguyên, Unix giây |
| `memo` | không | Nội dung chuyển khoản, lấy 300 ký tự đầu |
| `code` | không | Mã đơn tìm thấy trong nội dung, viết HOA; không có thì để `""` |
| `balanceOk` | không | `true` khi bên gửi đã kiểm tra số dư nối đúng giao dịch trước. Website mặc định không xét; chỉ khi bật `wallet.requireBalanceOk` thì khác `true` mới chờ duyệt tay |

## Mã đơn

`XP` + 6 ký tự trong `23456789ABCDEFGHJKMNPQRSTUVWXYZ`, có ít nhất một chữ số (không có `0 O 1 I L`).
Ví dụ `XP7K3M9Q`. Ngân hàng hay chèn thêm chữ hoặc bỏ khoảng trắng, nên tìm mã ở bất kỳ đâu trong nội dung,
không phân biệt hoa thường.

## Phản hồi

| Mã | Nghĩa | Bên gửi làm gì |
|---|---|---|
| 200 `{"ok":true,"status":"credited"}` | Đã cộng tiền | Xong |
| 200 `status` = `held` / `unmatched` | Đã lưu, chờ admin | Xong |
| 200 `status` = `duplicate` | `id` đã nhận rồi | Xong |
| 400 | Body sai quy tắc | Sửa lỗi, không gửi lại nguyên xi |
| 401 | Sai chữ ký, sai tên site hoặc timestamp lệch | Kiểm tra khóa và đồng hồ |
| 503 | Website chưa đặt khóa công khai | Báo admin |
| Khác / lỗi mạng | Chưa chắc đã lưu | Gửi lại, giãn dần, cùng `id` |

## Khóa

Bên gửi giữ khóa riêng, website chỉ giữ khóa công khai. Tạo cặp khóa (Node 20+):

```js
const { publicKey, privateKey } = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
const b64 = async (fmt, key) => Buffer.from(await crypto.subtle.exportKey(fmt, key)).toString("base64");
console.log("SIGNING_KEY (bí mật, chỉ bên gửi)  =", await b64("pkcs8", privateKey));
console.log("BANK_WEBHOOK_PUBLIC_KEY (cho web)  =", await b64("spki", publicKey));
```

Ký và gửi (chạy được trên Cloudflare Worker và Node):

```js
async function send(tx, signingKeyB64) {
  const body = JSON.stringify(tx);
  const ts = String(Math.floor(Date.now() / 1000));
  const der = Uint8Array.from(atob(signingKeyB64), (c) => c.charCodeAt(0));
  const key = await crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("Ed25519", key, new TextEncoder().encode(`${ts}.umbooo.${body}`));
  return fetch("https://umbooo.com/api/payments/bank/webhook", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-bank-timestamp": ts,
      "x-bank-signature": btoa(String.fromCharCode(...new Uint8Array(sig))),
    },
    body,
  });
}
```

## Phía website

- Server: biến `BANK_WEBHOOK_PUBLIC_KEY` trong `/etc/umbooo.env`, rồi khởi động lại dịch vụ.
- Cấu hình ví: `bankSiteId` = `umbooo`, `refPrefix` = `XP` (mặc định trong `studio/config/platform.yaml`,
  admin có thể đổi; bên gửi phải dùng đúng giá trị đang chạy).

## Tùy chọn: hiện trạng thái trong Admin → Ngân hàng

Đặt `BANK_WORKER_URL` và `BANK_WORKER_TOKEN` cho website. Bên gửi cung cấp, kiểm tra
`Authorization: Bearer <token>`:

- `GET /status` → `{"lastMail": 1798344000, "recentQuarantined": [{"id":1,"reason":"...","received_at":1798344000}],
  "failed": [{"event_id":"...","site":"umbooo","occurred_at":1798344000}]}` (hai mảng phải luôn có, được phép rỗng)
- `POST /retry` → `{"retried": 2}`
