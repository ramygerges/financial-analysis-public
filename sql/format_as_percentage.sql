CREATE DEFINER=`root`@`localhost` FUNCTION `format_as_percentage`(val DECIMAL(10,6)) RETURNS varchar(10) CHARSET utf8mb4
    DETERMINISTIC
BEGIN
    RETURN CONCAT(ROUND(val * 100, 0), '%');
END