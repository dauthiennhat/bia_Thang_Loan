-- ============================================================
-- NÂNG CẤP DATABASE HIỆN TẠI SANG MULTI-SHOP (GIỮ NGUYÊN DỮ LIỆU)
-- ============================================================
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

USE [BidaThangLoanDB];
GO

IF OBJECT_ID(N'dbo.Shops', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Shops (
        Id           INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        Username     NVARCHAR(100)     NOT NULL UNIQUE,
        PasswordHash NVARCHAR(256)     NOT NULL,
        OwnerName    NVARCHAR(150)     NOT NULL DEFAULT N'',
        CreatedAt    DATETIME2         NOT NULL DEFAULT SYSDATETIME()
    );
END
GO

IF OBJECT_ID(N'dbo.UserSessions', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.UserSessions (
        Token       NVARCHAR(128) NOT NULL PRIMARY KEY,
        ShopId      INT           NOT NULL,
        ExpiresAtMs BIGINT        NOT NULL,
        CreatedAt   DATETIME2     NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT FK_UserSessions_Shop FOREIGN KEY (ShopId)
            REFERENCES dbo.Shops(Id) ON DELETE CASCADE
    );
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.Shops WHERE Id = 1)
BEGIN
    -- Password mac dinh cho tai khoan mau 'thangloan' la '123456' (se duoc app cap nhat hash PBKDF2 chuan neu can)
    SET IDENTITY_INSERT dbo.Shops ON;
    INSERT INTO dbo.Shops (Id, Username, PasswordHash, OwnerName)
    VALUES (1, N'thangloan', N'PLAIN_INIT:123456', N'Bi a Thắng Loan');
    SET IDENTITY_INSERT dbo.Shops OFF;
END
GO

-- Cap nhat ShopSettings: chuyen PK tu Id sang ShopId neu can
IF COL_LENGTH(N'dbo.ShopSettings', N'ShopId') IS NULL
BEGIN
    ALTER TABLE dbo.ShopSettings ADD ShopId INT NOT NULL CONSTRAINT DF_ShopSettings_ShopId DEFAULT (1);
END
GO

IF COL_LENGTH(N'dbo.ShopSettings', N'Id') IS NOT NULL
BEGIN
    DECLARE @pkName SYSNAME;
    SELECT TOP 1 @pkName = kc.name
    FROM sys.key_constraints kc
    WHERE kc.parent_object_id = OBJECT_ID(N'dbo.ShopSettings') AND kc.type = 'PK';
    IF @pkName IS NOT NULL
        EXEC(N'ALTER TABLE dbo.ShopSettings DROP CONSTRAINT [' + @pkName + N']');

    DECLARE @chkName SYSNAME;
    SELECT TOP 1 @chkName = cc.name
    FROM sys.check_constraints cc
    WHERE cc.parent_object_id = OBJECT_ID(N'dbo.ShopSettings');
    IF @chkName IS NOT NULL
        EXEC(N'ALTER TABLE dbo.ShopSettings DROP CONSTRAINT [' + @chkName + N']');

    ALTER TABLE dbo.ShopSettings DROP COLUMN Id;
    ALTER TABLE dbo.ShopSettings ADD CONSTRAINT PK_ShopSettings_ShopId PRIMARY KEY (ShopId);
END
GO

-- Cap nhat BilliardTables
IF COL_LENGTH(N'dbo.BilliardTables', N'ShopId') IS NULL
BEGIN
    ALTER TABLE dbo.BilliardTables ADD ShopId INT NOT NULL CONSTRAINT DF_BilliardTables_ShopId DEFAULT (1);
END
GO

-- Cap nhat MenuItems
IF COL_LENGTH(N'dbo.MenuItems', N'ShopId') IS NULL
BEGIN
    ALTER TABLE dbo.MenuItems ADD ShopId INT NOT NULL CONSTRAINT DF_MenuItems_ShopId DEFAULT (1);
END
GO

-- Cap nhat TableOrders
IF COL_LENGTH(N'dbo.TableOrders', N'ShopId') IS NULL
BEGIN
    ALTER TABLE dbo.TableOrders ADD ShopId INT NOT NULL CONSTRAINT DF_TableOrders_ShopId DEFAULT (1);
END
GO

-- Cap nhat Invoices: them ShopId va doi UNIQUE Code -> (ShopId, Code)
IF COL_LENGTH(N'dbo.Invoices', N'ShopId') IS NULL
BEGIN
    ALTER TABLE dbo.Invoices ADD ShopId INT NOT NULL CONSTRAINT DF_Invoices_ShopId DEFAULT (1);
    DECLARE @uqName SYSNAME;
    SELECT TOP 1 @uqName = kc.name
    FROM sys.key_constraints kc
    WHERE kc.parent_object_id = OBJECT_ID(N'dbo.Invoices') AND kc.type = 'UQ';
    IF @uqName IS NOT NULL
    BEGIN
        EXEC(N'ALTER TABLE dbo.Invoices DROP CONSTRAINT [' + @uqName + N']');
    END
    ALTER TABLE dbo.Invoices ADD CONSTRAINT UQ_Invoices_ShopCode UNIQUE (ShopId, Code);
END
GO
