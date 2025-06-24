CREATE DEFINER=`root`@`localhost` FUNCTION `format_large_number`(number BIGINT) RETURNS varchar(20) CHARSET utf8mb4
    DETERMINISTIC
BEGIN
    RETURN CASE
        WHEN ABS(number) >= 1000000000 THEN CONCAT(ROUND(number / 1000000000, 2), ' Billion')
        WHEN ABS(number) >= 1000000 THEN CONCAT(ROUND(number / 1000000, 2), ' Million')
        ELSE CAST(number AS CHAR)
    END;
END