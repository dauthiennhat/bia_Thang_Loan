-- ============================================================
-- BI A THẮNG LOAN - SCHEMA ĐA CỬA HÀNG (MULTI-SHOP) - SQL SERVER
-- Database: BidaThangLoanDB
-- ============================================================
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF DB_ID(N'BidaThangLoanDB') IS NULL
BEGIN
    CREATE DATABASE [BidaThangLoanDB];
END
GO

USE [BidaThangLoanDB];
GO

-- 0. Tài khoản các quán (Multi-tenant)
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

-- 1. Cài đặt quán (mỗi ShopId có 1 dòng)
IF OBJECT_ID(N'dbo.ShopSettings', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.ShopSettings (
        ShopId       INT           NOT NULL PRIMARY KEY,
        ShopName     NVARCHAR(150) NOT NULL DEFAULT N'BI A THẮNG LOAN',
        Phone        NVARCHAR(50)  NOT NULL DEFAULT N'',
        Address      NVARCHAR(300) NOT NULL DEFAULT N'',
        DefaultRate  INT           NOT NULL DEFAULT 60000,
        UpdatedAt    DATETIME2     NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT FK_ShopSettings_Shop FOREIGN KEY (ShopId)
            REFERENCES dbo.Shops(Id) ON DELETE CASCADE
    );
END
GO

-- 2. Danh sách bàn bi-a
IF OBJECT_ID(N'dbo.BilliardTables', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.BilliardTables (
        Id           NVARCHAR(80)   NOT NULL PRIMARY KEY,
        ShopId       INT            NOT NULL,
        Name         NVARCHAR(100)  NOT NULL,
        TableType    NVARCHAR(50)   NOT NULL,
        HourlyRate   INT            NOT NULL DEFAULT 60000,
        Status       NVARCHAR(20)   NOT NULL DEFAULT N'empty',
        StartTimeMs  BIGINT         NULL,
        StartTimeAt  DATETIME2      NULL,
        Note         NVARCHAR(500)  NOT NULL DEFAULT N'',
        DiscountVal  DECIMAL(18, 2) NOT NULL DEFAULT 0,
        DiscountType NVARCHAR(20)   NOT NULL DEFAULT N'vnd',
        SortOrder    INT            NOT NULL DEFAULT 0,
        CreatedAt    DATETIME2      NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT FK_BilliardTables_Shop FOREIGN KEY (ShopId)
            REFERENCES dbo.Shops(Id) ON DELETE CASCADE
    );
END
GO

-- 3. Thực đơn quầy nước & đồ ăn vặt
IF OBJECT_ID(N'dbo.MenuItems', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.MenuItems (
        Id        NVARCHAR(80)  NOT NULL PRIMARY KEY,
        ShopId    INT           NOT NULL,
        Name      NVARCHAR(150) NOT NULL,
        Category  NVARCHAR(80)  NOT NULL,
        Price     INT           NOT NULL DEFAULT 0,
        Icon      NVARCHAR(16)  NOT NULL DEFAULT N'🥤',
        CreatedAt DATETIME2     NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT FK_MenuItems_Shop FOREIGN KEY (ShopId)
            REFERENCES dbo.Shops(Id) ON DELETE CASCADE
    );
END
GO

-- 4. Món đang gọi tại bàn
IF OBJECT_ID(N'dbo.TableOrders', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.TableOrders (
        Id         INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        ShopId     INT               NOT NULL,
        TableId    NVARCHAR(80)      NOT NULL,
        MenuItemId NVARCHAR(80)      NULL,
        ItemName   NVARCHAR(150)     NOT NULL,
        UnitPrice  INT               NOT NULL,
        Quantity   INT               NOT NULL CHECK (Quantity > 0),
        CreatedAt  DATETIME2         NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT FK_TableOrders_Table FOREIGN KEY (TableId)
            REFERENCES dbo.BilliardTables(Id) ON DELETE CASCADE,
        CONSTRAINT FK_TableOrders_Menu FOREIGN KEY (MenuItemId)
            REFERENCES dbo.MenuItems(Id) ON DELETE NO ACTION
    );
END
GO

-- 5. Hóa đơn đã thanh toán
IF OBJECT_ID(N'dbo.Invoices', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Invoices (
        Id              INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        ShopId          INT               NOT NULL,
        Code            NVARCHAR(50)      NOT NULL,
        InvoiceType     NVARCHAR(20)      NOT NULL,
        TableId         NVARCHAR(80)      NULL,
        TableName       NVARCHAR(120)     NOT NULL,
        TableType       NVARCHAR(50)      NULL,
        StartTimeMs     BIGINT            NULL,
        EndTimeMs       BIGINT            NOT NULL,
        StartTimeAt     DATETIME2         NULL,
        EndTimeAt       DATETIME2         NOT NULL DEFAULT SYSDATETIME(),
        DurationMinutes INT               NOT NULL DEFAULT 0,
        HourlyRate      INT               NOT NULL DEFAULT 0,
        TimeCost        INT               NOT NULL DEFAULT 0,
        DrinkCost       INT               NOT NULL DEFAULT 0,
        Discount        INT               NOT NULL DEFAULT 0,
        Total           INT               NOT NULL DEFAULT 0,
        Note            NVARCHAR(500)     NOT NULL DEFAULT N'',
        CONSTRAINT UQ_Invoices_ShopCode UNIQUE (ShopId, Code),
        CONSTRAINT FK_Invoices_Shop FOREIGN KEY (ShopId)
            REFERENCES dbo.Shops(Id) ON DELETE CASCADE
    );
END
GO

-- 6. Chi tiết món trong hóa đơn
IF OBJECT_ID(N'dbo.InvoiceItems', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.InvoiceItems (
        Id         INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        InvoiceId  INT               NOT NULL,
        MenuItemId NVARCHAR(80)      NULL,
        ItemName   NVARCHAR(150)     NOT NULL,
        UnitPrice  INT               NOT NULL,
        Quantity   INT               NOT NULL,
        LineTotal  AS (UnitPrice * Quantity) PERSISTED,
        CONSTRAINT FK_InvoiceItems_Invoice FOREIGN KEY (InvoiceId)
            REFERENCES dbo.Invoices(Id) ON DELETE CASCADE
    );
END
GO
