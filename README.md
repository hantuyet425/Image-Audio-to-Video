# Tạo video truyện với GitHub Actions

1. Upload **một ảnh** PNG/JPG/WebP vào thư mục gốc repo. Workflow chọn ảnh được commit gần nhất; cùng ảnh xuất hiện 3 giây đầu và 3 giây cuối.
2. Thêm link tải trực tiếp HTTPS của các video nền vào `background_videos.txt`, mỗi dòng một link. Chỉ thêm link công khai được phép chia sẻ và sử dụng, vì repo có thể công khai.
3. Actions > Run workflow: dán link audio, chọn độ phân giải. Chế độ mặc định `background` chọn ngẫu nhiên một video nền hợp lệ, cắt hoặc lặp lại đúng video đó tới đủ thời lượng. Âm thanh video nền bị bỏ. Chế độ `static` giữ ảnh suốt video (không cần link nền).
4. Chọn giới hạn bitrate video (mặc định 1000 kbps; 500 tiết kiệm dung lượng, 2000/4000 chất lượng cao hơn).
5. Tải artifact `output-video` chứa `output.mp4` khi merge thành công.

Audio phát liên tục từ đầu tới cuối. Hai đoạn ảnh 3 giây nằm trong thời lượng audio, không cộng thêm 6 giây. Với audio không quá 6 giây, toàn bộ là ảnh. Video đầu ra H.264, 24 fps, AAC 192 kbps. Mỗi job xử lý 10 phút (job cuối có thể ngắn hơn), tối đa 20 job song song tùy runner. Giới hạn ma trận 256 job; dung lượng ổ đĩa và artifact có thể giới hạn thực tế thấp hơn. Mỗi job chỉ render video; bước cuối ghép bằng stream copy và mux audio một lần. Chạy lại job lỗi dùng cùng video nền đã lưu trong artifact (3 ngày). Artifact thành phẩm giữ 7 ngày. Link phải trả về file video/audio thực, không phải HTML.
