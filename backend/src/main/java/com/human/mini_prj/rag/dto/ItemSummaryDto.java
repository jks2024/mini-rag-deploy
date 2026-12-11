package com.human.mini_prj.rag.dto;

public record ItemSummaryDto(Long itemId, String name, int price, int stock, String status, String detail) {
}