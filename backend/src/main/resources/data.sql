SET @exists := (SELECT COUNT(*) FROM information_schema.statistics
                WHERE table_schema = DATABASE() AND table_name = 'board'
                  AND index_name = 'ft_board_title_content');
SET @ddl := IF(@exists = 0,
    'ALTER TABLE board ADD FULLTEXT INDEX ft_board_title_content (title, content) WITH PARSER ngram',
    'SELECT 1');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- [RAG 12장] Agent 의 item_lookup 도구용 예시 상품
-- data.sql 은 Spring 이 시작할 때마다 실행됨(spring.sql.init.mode=always) → "없을 때만" 넣는다 (11장 FULLTEXT 와 같은 멱등 원칙)
-- VALUES 로 바로 넣으면 재시작할 때마다 상품이 3개씩 늘어남
-- 컬럼 이름은 JPA 기본 이름 전략(itemNm → item_nm, stockNumber → stock_number)을 따름
INSERT INTO item (item_nm, price, stock_number, item_detail, item_sell_status, reg_time, update_time)
SELECT '노트북 15인치', 1290000, 5, '16GB 메모리, 512GB SSD. 수업용 개발 노트북', 'SELL', NOW(), NOW() FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM item WHERE item_nm = '노트북 15인치');

INSERT INTO item (item_nm, price, stock_number, item_detail, item_sell_status, reg_time, update_time)
SELECT '무선 마우스', 25000, 30, '저소음 클릭, USB 수신기 포함', 'SELL', NOW(), NOW() FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM item WHERE item_nm = '무선 마우스');

-- 재고 0 + SOLD_OUT: "키보드 살 수 있어?" → 품절 답변 확인용
INSERT INTO item (item_nm, price, stock_number, item_detail, item_sell_status, reg_time, update_time)
SELECT '기계식 키보드', 89000, 0, '적축 스위치, 한글 각인', 'SOLD_OUT', NOW(), NOW() FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM item WHERE item_nm = '기계식 키보드');
