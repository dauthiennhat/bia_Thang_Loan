-- ============================================================
-- DỮ LIỆU MẪU BAN ĐẦU CHO BI A THẮNG LOAN
-- ============================================================
USE [BidaThangLoanDB];
GO

IF NOT EXISTS (SELECT 1 FROM dbo.ShopSettings WHERE Id = 1)
BEGIN
    INSERT INTO dbo.ShopSettings (Id, ShopName, Phone, Address, DefaultRate)
    VALUES (1, N'BI A THẮNG LOAN', N'0988 123 456', N'Số 168 Đường Lớn, Thị xã Từ Sơn, Bắc Ninh', 60000);
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.MenuItems)
BEGIN
    INSERT INTO dbo.MenuItems (Id, Name, Category, Price, Icon) VALUES
    (N'm1',  N'Trà sữa trân châu đường đen', N'Trà sữa',        30000, N'🧋'),
    (N'm2',  N'Trà sữa matcha kem cheese',   N'Trà sữa',        35000, N'🍵'),
    (N'm3',  N'Trà đào cam sả',              N'Trà sữa',        28000, N'🍑'),
    (N'm4',  N'Trà chanh giã tay',           N'Nước giải khát', 20000, N'🍋'),
    (N'm5',  N'Sting dâu',                   N'Nước giải khát', 15000, N'🥤'),
    (N'm6',  N'Bò húc (Redbull)',            N'Nước giải khát', 20000, N'⚡'),
    (N'm7',  N'Cà phê sữa đá',               N'Nước giải khát', 22000, N'☕'),
    (N'm8',  N'Nước suối Aquafina',          N'Nước giải khát', 10000, N'💧'),
    (N'm9',  N'Hướng dương rang bơ',         N'Đồ ăn vặt',      20000, N'🌻'),
    (N'm10', N'Khô gà lá chanh',             N'Đồ ăn vặt',      30000, N'🍗');
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.BilliardTables)
BEGIN
    DECLARE @NowMs BIGINT = DATEDIFF_BIG(MILLISECOND, '1970-01-01', SYSUTCDATETIME());
    DECLARE @Table2StartMs BIGINT = @NowMs - (47 * 60 * 1000);

    INSERT INTO dbo.BilliardTables (Id, Name, TableType, HourlyRate, Status, StartTimeMs, StartTimeAt, Note, DiscountVal, DiscountType, SortOrder) VALUES
    (N't1', N'Bàn 01',    N'Lỗ',    60000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 1),
    (N't2', N'Bàn 02',    N'Lỗ',    60000, N'playing', @Table2StartMs, DATEADD(MINUTE, -47, SYSDATETIME()), N'Khách quen', 0, N'vnd', 2),
    (N't3', N'Bàn 03',    N'Lỗ',    60000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 3),
    (N't4', N'Bàn 04',    N'Lỗ',    60000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 4),
    (N't5', N'Bàn 05',    N'Phăng', 50000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 5),
    (N't6', N'Bàn 06',    N'Phăng', 50000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 6),
    (N't7', N'Bàn VIP 1', N'Lỗ',    80000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 7),
    (N't8', N'Bàn VIP 2', N'Lỗ',    80000, N'empty',   NULL,           NULL,                                N'',          0, N'vnd', 8);

    INSERT INTO dbo.TableOrders (TableId, MenuItemId, ItemName, UnitPrice, Quantity) VALUES
    (N't2', N'm1', N'Trà sữa trân châu đường đen', 30000, 2),
    (N't2', N'm5', N'Sting dâu',                   15000, 1);
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.Invoices)
BEGIN
    DECLARE @NowMs2 BIGINT = DATEDIFF_BIG(MILLISECOND, '1970-01-01', SYSUTCDATETIME());
    DECLARE @InvStartMs BIGINT = @NowMs2 - (180 * 60 * 1000);
    DECLARE @InvEndMs BIGINT   = @NowMs2 - (90 * 60 * 1000);
    DECLARE @Code NVARCHAR(50) = N'HD' + RIGHT(CAST(@NowMs2 AS NVARCHAR(20)), 6);

    INSERT INTO dbo.Invoices (Code, InvoiceType, TableId, TableName, TableType, StartTimeMs, EndTimeMs, StartTimeAt, EndTimeAt, DurationMinutes, HourlyRate, TimeCost, DrinkCost, Discount, Total, Note)
    VALUES (@Code, N'table', N't1', N'Bàn 01', N'Lỗ', @InvStartMs, @InvEndMs, DATEADD(MINUTE, -180, SYSDATETIME()), DATEADD(MINUTE, -90, SYSDATETIME()), 90, 60000, 90000, 60000, 0, 150000, N'Hóa đơn mẫu');

    DECLARE @InvId INT = SCOPE_IDENTITY();
    INSERT INTO dbo.InvoiceItems (InvoiceId, MenuItemId, ItemName, UnitPrice, Quantity)
    VALUES (@InvId, N'm1', N'Trà sữa trân châu đường đen', 30000, 2);
END
ELSE IF NOT EXISTS (SELECT 1 FROM dbo.InvoiceItems)
BEGIN
    DECLARE @ExistingInvId INT = (SELECT TOP 1 Id FROM dbo.Invoices ORDER BY Id ASC);
    IF @ExistingInvId IS NOT NULL
    BEGIN
        INSERT INTO dbo.InvoiceItems (InvoiceId, MenuItemId, ItemName, UnitPrice, Quantity)
        VALUES (@ExistingInvId, N'm1', N'Trà sữa trân châu đường đen', 30000, 2);
    END
END
GO
