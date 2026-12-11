SET @exists := (SELECT COUNT(*) FROM information_schema.statistics
                WHERE table_schema = DATABASE() AND table_name = 'board'
                  AND index_name = 'ft_board_title_content');
SET @ddl := IF(@exists = 0,
    'ALTER TABLE board ADD FULLTEXT INDEX ft_board_title_content (title, content) WITH PARSER ngram',
    'SELECT 1');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;